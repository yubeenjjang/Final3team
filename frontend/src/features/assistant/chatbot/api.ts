import { apiGet, apiPost, createRequestId } from "@/lib/api/client";
import type { components } from "@/lib/api/schema";
import type { RouteAccess } from "@/features/routes/return/api";

export type AssistantRouteContext = Pick<components["schemas"]["AssistantContext"], "route_request_id"> & {
  destination?: components["schemas"]["PlaceEndpoint"];
};
type AssistantRequest = components["schemas"]["AssistantRequest"] & {
  context?: components["schemas"]["AssistantContext"] & AssistantRouteContext;
};
interface AssistantSubmission {
  run_id: string;
  conversation_id: string;
  run_access_token: string;
  inferred_destination?: unknown;
}

interface AssistantRun {
  run_status?: "queued" | "running" | "succeeded" | "failed";
  status?: AssistantRun["run_status"];
  answer?: string | null;
  reply?: string;
  message?: string;
  route_request_id?: string | null;
  route_access_token?: string | null;
  route_festival_id?: unknown;
  evidence?: unknown;
  error?: { message?: string } | null;
}

interface FestivalEdition {
  title: string;
  number?: number;
  startsOn: string;
  endsOn?: string;
}

interface AssistantReference {
  title: string;
  publisher?: string;
  url: string;
  checkedAt?: string;
}

interface AssistantLicenseAttribution {
  rightsHolder: string;
  name: string;
  url: string;
  adaptationNotice: string;
}

export interface AssistantSource {
  id: string;
  title: string;
  publisher?: string;
  author?: "team" | "source";
  url?: string;
  checkedAt?: string;
  edition?: FestivalEdition;
  references?: AssistantReference[];
  licenseAttribution?: AssistantLicenseAttribution;
}

function citationText(value: unknown): string | undefined {
  return typeof value === "string" ? value.trim() || undefined : undefined;
}

function citationUrl(value: unknown): string | undefined {
  if (typeof value !== "string") return undefined;
  try {
    const url = new URL(value);
    return url.protocol === "https:" && !url.username && !url.password ? url.href : undefined;
  } catch {
    return undefined;
  }
}

function citationDate(value: unknown): string | undefined {
  const date = citationText(value);
  return date && /^\d{4}-\d{2}-\d{2}(?:$|T)/.test(date) ? date.slice(0, 10) : undefined;
}

function readEdition(value: unknown): FestivalEdition | undefined {
  if (!value || typeof value !== "object") return undefined;
  const fields = value as Record<string, unknown>;
  const title = citationText(fields.festival_title);
  const startsOn = citationDate(fields.starts_on);
  if (!title || !startsOn) return undefined;
  const number = fields.edition_number;
  return {
    title,
    startsOn,
    endsOn: citationDate(fields.ends_on),
    number: typeof number === "number" && Number.isInteger(number) && number > 0 ? number : undefined,
  };
}

function readReferences(value: unknown): AssistantReference[] | undefined {
  if (!Array.isArray(value)) return undefined;
  const references = new Map<string, AssistantReference>();
  for (const item of value) {
    if (!item || typeof item !== "object") continue;
    const title = citationText(item.title);
    const url = citationUrl(item.url);
    if (title && url && !references.has(url)) {
      references.set(url, {
        title, url, publisher: citationText(item.publisher), checkedAt: citationDate(item.checked_on),
      });
    }
  }
  return [...references.values()];
}

function readLicenseAttribution(value: unknown): AssistantLicenseAttribution | undefined {
  if (!value || typeof value !== "object") return undefined;
  const fields = value as Record<string, unknown>;
  const rightsHolder = citationText(fields.rights_holder);
  const name = citationText(fields.license_name);
  const url = citationUrl(fields.license_url);
  const adaptationNotice = citationText(fields.adaptation_notice);
  if (!rightsHolder || name !== "CC BY 4.0" || url !== "https://creativecommons.org/licenses/by/4.0/" || !adaptationNotice) {
    return undefined;
  }
  return { rightsHolder, name, url, adaptationNotice };
}

function readSources(evidence: unknown): AssistantSource[] {
  if (!Array.isArray(evidence)) return [];
  const sources = new Map<string, AssistantSource>();
  for (const item of evidence) {
    if (!item || typeof item !== "object") continue;
    const id = citationText(item.ref);
    const title = citationText(item.title);
    if (!id || !title || sources.has(id)) continue;
    sources.set(id, {
      id,
      title,
      publisher: citationText(item.publisher),
      author: item.authored_by === "team" || item.authored_by === "source" ? item.authored_by : undefined,
      url: citationUrl(item.source_url),
      checkedAt: citationDate(item.source_checked_on) ?? citationDate(item.verified_at),
      edition: readEdition(item.festival_edition),
      references: readReferences(item.references),
      licenseAttribution: readLicenseAttribution(item.license_attribution),
    });
  }
  return [...sources.values()];
}

export interface AssistantAnswer {
  text: string;
  route?: RouteAccess;
  routeRequestId?: string;
  inferredDestination?: string;
  routeFestivalId?: string;
  sources?: AssistantSource[];
  conversation: AssistantConversation;
}

export interface AssistantConversation {
  id: string;
  accessToken: string;
}

function waitForNextPoll(signal: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    signal.throwIfAborted();
    const timer = setTimeout(() => {
      signal.removeEventListener("abort", cancel);
      resolve();
    }, 1000);

    function cancel() {
      clearTimeout(timer);
      reject(signal.reason);
    }

    signal.addEventListener("abort", cancel, { once: true });
  });
}

export async function askAssistant(
  message: string,
  festivalId: string | undefined,
  signal: AbortSignal,
  conversation?: AssistantConversation,
  routeContext?: AssistantRouteContext,
): Promise<AssistantAnswer> {
  const crowdDemoRequestId =
    process.env.NODE_ENV === "development" &&
    process.env.NEXT_PUBLIC_CROWD_DEMO_ENABLED === "true" &&
    festivalId === "fst_01M835B57450M888RBNEFVRWWA" &&
    message.trim() === "서울빛초롱축제 주변 혼잡도를 알려줘" &&
    !conversation
      ? process.env.NEXT_PUBLIC_CROWD_DEMO_REQUEST_ID
      : undefined;
  const request: AssistantRequest = {
    request_id: crowdDemoRequestId ?? createRequestId(),
    message,
    conversation_id: conversation?.id,
    context: festivalId || routeContext ? { festival_id: festivalId, ...routeContext } : undefined,
  };
  const { run_id, conversation_id, run_access_token, inferred_destination } = await apiPost<AssistantSubmission>(
    "/assistant/query", request, {
      headers: conversation
        ? { "X-Run-Access-Token": conversation.accessToken }
        : undefined,
      signal,
      timeoutMs: 10_000,
    },
  );
  const inferredDestination = typeof inferred_destination === "string" ? inferred_destination.trim() : "";

  // The assistant worker may spend up to 30 seconds on one model/tool attempt.
  // Keep polling long enough for a real LLM response instead of failing after 10 seconds.
  for (let attempt = 0; attempt < 60; attempt += 1) {
    await waitForNextPoll(signal);
    const run = await apiGet<AssistantRun>(`/assistant/runs/${encodeURIComponent(run_id)}`, {
      headers: { "X-Run-Access-Token": run_access_token },
      signal,
      timeoutMs: crowdDemoRequestId ? 60_000 : 10_000,
      skipAuthRefresh: true,
    });
    const status = run.run_status ?? run.status;
    if (status === "failed") {
      throw new Error(run.error?.message ?? "답변을 생성하지 못했어요.");
    }
    if (status === "succeeded") {
      return {
        text: run.answer ?? run.reply ?? run.message ?? "답변을 확인했어요.",
        routeRequestId: run.route_request_id ?? undefined,
        route: run.route_request_id && run.route_access_token
          ? { id: run.route_request_id, token: run.route_access_token }
          : undefined,
        inferredDestination: inferredDestination && [...inferredDestination].length <= 100
          && !inferredDestination.includes("\0") && !/[\uD800-\uDFFF]/u.test(inferredDestination)
          ? inferredDestination : undefined,
        routeFestivalId: typeof run.route_festival_id === "string" && /^fst_[0-9A-Za-z]{6,26}$/.test(run.route_festival_id)
          ? run.route_festival_id : undefined,
        sources: readSources(run.evidence),
        conversation: { id: conversation_id, accessToken: run_access_token },
      };
    }
  }

  throw new Error("응답이 지연되고 있어요. 잠시 후 다시 물어봐 주세요.");
}

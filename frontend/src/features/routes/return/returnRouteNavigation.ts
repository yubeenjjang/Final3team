const ASSISTANT_RETURN_KEY = "noldaga.assistant-return";
const ASSISTANT_RETURN_TTL_MS = 5 * 60_000;

interface AssistantReturnRequest {
  id: string;
  festivalId: string;
  destination: string;
}

export function rememberAssistantReturn(request: AssistantReturnRequest): void {
  window.sessionStorage.setItem(ASSISTANT_RETURN_KEY, JSON.stringify({
    ...request,
    expiresAt: Date.now() + ASSISTANT_RETURN_TTL_MS,
  }));
}

export function readAssistantReturn(id: string, festivalId?: string): AssistantReturnRequest | undefined {
  try {
    const raw = window.sessionStorage.getItem(ASSISTANT_RETURN_KEY);
    if (!raw) return undefined;
    const request = JSON.parse(raw) as AssistantReturnRequest & { expiresAt: number };
    if (request.id === id && request.festivalId === festivalId && request.expiresAt > Date.now()) {
      return request;
    }
  } catch {
    return undefined;
  }
}

export const RETURN_ROUTE_RESET_EVENT = "noldaga:return-route-reset";

export function requestReturnRouteReset() {
  window.dispatchEvent(new Event(RETURN_ROUTE_RESET_EVENT));
}

export function createRouteRequestId() {
  if (typeof crypto.randomUUID === "function") return crypto.randomUUID();

  // randomUUID is restricted to secure contexts. Keep UUID v4 on HTTP as well.
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const hex = Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
  return [hex.slice(0, 8), hex.slice(8, 12), hex.slice(12, 16), hex.slice(16, 20), hex.slice(20)].join("-");
}

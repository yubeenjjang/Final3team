const ASSISTANT_RETURN_TTL_MS = 60_000;

interface AssistantReturnRequest {
  id: string;
  festivalId: string;
  destination: string;
  originName?: string;
}

let pending: (AssistantReturnRequest & { expiresAt: number }) | undefined;
let expiryTimer: number | undefined;

export function clearAssistantReturn(id?: string): void {
  if (id && pending?.id !== id) return;
  pending = undefined;
  window.clearTimeout(expiryTimer);
  window.removeEventListener("pagehide", clearOnPageHide);
}

function clearOnPageHide() {
  clearAssistantReturn();
}

export function rememberAssistantReturn(request: AssistantReturnRequest): void {
  clearAssistantReturn();
  pending = { ...request, expiresAt: Date.now() + ASSISTANT_RETURN_TTL_MS };
  expiryTimer = window.setTimeout(clearOnPageHide, ASSISTANT_RETURN_TTL_MS);
  window.addEventListener("pagehide", clearOnPageHide);
}

export function readAssistantReturn(id: string, festivalId?: string): AssistantReturnRequest | undefined {
  if (pending?.id === id && pending.festivalId === festivalId && pending.expiresAt > Date.now()) {
    return { id: pending.id, festivalId: pending.festivalId, destination: pending.destination, ...(pending.originName ? { originName: pending.originName } : {}) };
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

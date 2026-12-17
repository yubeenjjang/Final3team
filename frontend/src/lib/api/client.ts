import {
  clearAuthSession,
  getAccessToken,
  getAuthSessionVersion,
  getRefreshToken,
  updateAccessTokens,
} from "./auth";

// Use the current web origin by default. Next.js proxies this path to the API
// process, so a browser opened from another PC does not accidentally call that
// PC's own localhost:8000.
const DEFAULT_API_BASE = "/api/v1";
const REQUEST_ID_ALPHABET =
  "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz";
const REQUEST_ID_LENGTH = 26;

export interface ApiErrorParams {
  status: number;
  code: string;
  message: string;
  requestId: string;
  retryable: boolean;
}

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly requestId: string;
  readonly retryable: boolean;

  constructor(params: ApiErrorParams) {
    super(params.message);
    this.name = "ApiError";
    this.status = params.status;
    this.code = params.code;
    this.requestId = params.requestId;
    this.retryable = params.retryable;
  }
}

export interface ApiRequestOptions {
  method?: "GET" | "POST" | "PUT" | "PATCH" | "DELETE";
  query?: Record<string, string | number | boolean | null | undefined>;
  body?: unknown;
  headers?: Record<string, string>;
  signal?: AbortSignal;
  timeoutMs?: number;
  skipAuth?: boolean;
  skipAuthRefresh?: boolean;
  onResponse?: (response: Response) => void;
  onResponseHeaders?: (headers: Headers) => void;
}

let mockDataDetected = false;
const mockListeners = new Set<() => void>();

export function isMockDataDetected(): boolean {
  return mockDataDetected;
}

export function getMockDataServerSnapshot(): boolean {
  return false;
}

export function markMockDataDetected(): void {
  if (mockDataDetected) {
    return;
  }
  mockDataDetected = true;
  mockListeners.forEach((listener) => {
    listener();
  });
}

export function subscribeMockData(listener: () => void): () => void {
  mockListeners.add(listener);
  return () => {
    mockListeners.delete(listener);
  };
}

export function resetMockDataDetected(): void {
  if (!mockDataDetected) {
    return;
  }
  mockDataDetected = false;
  mockListeners.forEach((listener) => {
    listener();
  });
}

export function getApiBase(): string {
  const configured = process.env.NEXT_PUBLIC_API_BASE;
  if (configured && configured.trim().length > 0) {
    return configured.trim().replace(/\/+$/, "");
  }
  return DEFAULT_API_BASE;
}

export function getWsUrl(
  path: string,
  query?: Record<string, string | number | boolean | null | undefined>,
): string {
  const apiBase = getApiBase();
  const base = /^https?:\/\//i.test(apiBase)
    ? apiBase.replace(/^http(s?):\/\//i, "ws$1://")
    : typeof window !== "undefined"
      ? `${window.location.protocol === "https:" ? "wss:" : "ws:"}//${window.location.host}${apiBase.startsWith("/") ? "" : "/"}${apiBase}`
      : `ws://localhost:3000${apiBase.startsWith("/") ? "" : "/"}${apiBase}`;
  const normalizedPath = path.startsWith("/") ? path : `/${path}`;
  const url = `${base}${normalizedPath}`;
  if (!query) {
    return url;
  }
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    if (value !== undefined && value !== null && value !== "") {
      params.set(key, String(value));
    }
  }
  const serialized = params.toString();
  return serialized ? `${url}?${serialized}` : url;
}

export function createRequestId(): string {
  const bytes = new Uint8Array(REQUEST_ID_LENGTH);
  if (typeof globalThis.crypto !== "undefined" && globalThis.crypto.getRandomValues) {
    globalThis.crypto.getRandomValues(bytes);
  } else {
    for (let i = 0; i < REQUEST_ID_LENGTH; i += 1) {
      bytes[i] = Math.floor(Math.random() * 256);
    }
  }

  let suffix = "";
  for (let i = 0; i < REQUEST_ID_LENGTH; i += 1) {
    suffix += REQUEST_ID_ALPHABET[bytes[i] % REQUEST_ID_ALPHABET.length];
  }
  return `req_${suffix}`;
}

function buildUrl(
  path: string,
  query?: Record<string, string | number | boolean | null | undefined>,
): string {
  const base = getApiBase();
  const normalizedPath = path.startsWith("/") ? path : `/${path}`;
  const url = `${base}${normalizedPath}`;

  if (!query) {
    return url;
  }

  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    if (value !== undefined && value !== null && value !== "") {
      params.set(key, String(value));
    }
  }

  const serialized = params.toString();
  return serialized ? `${url}?${serialized}` : url;
}

interface RawErrorEnvelope {
  error?: {
    code?: unknown;
    message?: unknown;
    request_id?: unknown;
    retryable?: unknown;
  };
  detail?: unknown;
}

function toApiError(
  status: number,
  body: unknown,
  fallbackRequestId: string,
): ApiError {
  if (body && typeof body === "object") {
    const envelope = body as RawErrorEnvelope;
    if (envelope.error && typeof envelope.error === "object") {
      const err = envelope.error;
      return new ApiError({
        status,
        code: typeof err.code === "string" ? err.code : "HTTP_ERROR",
        message:
          typeof err.message === "string"
            ? err.message
            : "요청 처리에 실패했어요",
        requestId:
          typeof err.request_id === "string"
            ? err.request_id
            : fallbackRequestId,
        retryable: Boolean(err.retryable),
      });
    }

    if (status === 422 && "detail" in envelope) {
      let detailMessage = "입력값을 확인해 주세요";
      if (typeof envelope.detail === "string") {
        detailMessage = envelope.detail;
      } else if (
        Array.isArray(envelope.detail) &&
        envelope.detail.length > 0 &&
        typeof envelope.detail[0]?.msg === "string"
      ) {
        detailMessage = envelope.detail[0].msg;
      }
      return new ApiError({
        status,
        code: "VALIDATION_ERROR",
        message: detailMessage,
        requestId: fallbackRequestId,
        retryable: false,
      });
    }
  }

  return new ApiError({
    status,
    code: "HTTP_ERROR",
    message: "요청 처리에 실패했어요",
    requestId: fallbackRequestId,
    retryable: status >= 500,
  });
}

interface AuthTokens {
  accessToken: string;
  refreshToken: string;
}

let activeRefresh: { session: number; promise: Promise<AuthTokens | null> } | undefined;

async function requestTokenRefresh(refreshToken: string): Promise<AuthTokens> {
  const data = await apiPost<{ access_token?: string; refresh_token?: string }>(
    "/auth/refresh",
    { refresh_token: refreshToken },
    { skipAuth: true },
  );
  if (typeof data.access_token !== "string" || !data.access_token) {
    throw new Error("AUTH_REFRESH_INVALID");
  }
  return {
    accessToken: data.access_token,
    refreshToken: typeof data.refresh_token === "string" ? data.refresh_token : refreshToken,
  };
}

async function refreshAccessForRequest(
  session: number,
  usedToken: string | null,
): Promise<boolean> {
  if (session !== getAuthSessionVersion()) return false;

  const currentToken = getAccessToken();
  if (currentToken !== usedToken) return Boolean(currentToken);
  if (activeRefresh?.session === session) return Boolean(await activeRefresh.promise);

  const refreshToken = getRefreshToken();
  if (!refreshToken) return false;

  const promise = requestTokenRefresh(refreshToken).then((tokens) => {
    if (session === getAuthSessionVersion()) updateAccessTokens(tokens);
    return tokens;
  }).catch(() => {
    if (session === getAuthSessionVersion()) clearAuthSession();
    return null;
  }).finally(() => {
    if (activeRefresh?.session === session) activeRefresh = undefined;
  });

  activeRefresh = { session, promise };
  return Boolean(await promise);
}

export async function logoutAuthSession(): Promise<void> {
  const session = getAuthSessionVersion();
  const accessToken = getAccessToken();
  const refreshToken = getRefreshToken();
  const pendingRefresh = activeRefresh?.session === session ? activeRefresh.promise : undefined;
  clearAuthSession();
  if (!refreshToken) return;

  function revoke(tokens: { accessToken: string | null; refreshToken: string }) {
    return apiPost("/auth/logout", { refresh_token: tokens.refreshToken }, {
      skipAuth: true,
      headers: tokens.accessToken ? { Authorization: `Bearer ${tokens.accessToken}` } : undefined,
    });
  }

  // Revoke the rotated credentials if a protected request was already refreshing them.
  if (pendingRefresh) {
    const tokens = await pendingRefresh;
    if (!tokens) throw new Error("AUTH_REFRESH_FAILED");
    await revoke(tokens);
    return;
  }

  try {
    await revoke({ accessToken, refreshToken });
  } catch (error) {
    if (!(error instanceof ApiError) || error.status !== 401) throw error;
    await revoke(await requestTokenRefresh(refreshToken));
  }
}

export async function apiFetch<T>(
  path: string,
  options: ApiRequestOptions = {},
): Promise<T> {
  const { timeoutMs, signal } = options;
  if (timeoutMs === undefined) return sendRequest<T>(path, options);

  signal?.throwIfAborted();
  const requestId = createRequestId();
  const controller = new AbortController();
  const cancel = () => controller.abort(signal?.reason);
  signal?.addEventListener("abort", cancel, { once: true });

  const timeout = setTimeout(() => {
    controller.abort(new ApiError({
      status: 0,
      code: "REQUEST_TIMEOUT",
      message: "서버 응답 시간이 초과됐어요.",
      requestId,
      retryable: true,
    }));
  }, timeoutMs);
  const canceled = new Promise<never>((_, reject) => {
    controller.signal.addEventListener("abort", () => reject(controller.signal.reason), { once: true });
  });

  try {
    return await Promise.race([
      sendRequest<T>(path, { ...options, signal: controller.signal }, requestId),
      canceled,
    ]);
  } finally {
    clearTimeout(timeout);
    signal?.removeEventListener("abort", cancel);
  }
}

async function sendRequest<T>(
  path: string,
  options: ApiRequestOptions,
  requestId = createRequestId(),
): Promise<T> {
  const {
    method = "GET",
    query,
    body,
    headers: customHeaders,
    signal,
    skipAuth = false,
    skipAuthRefresh = false,
  } = options;

  const headers = new Headers(customHeaders);
  headers.set("X-Request-ID", requestId);

  if (body !== undefined && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }

  signal?.throwIfAborted();
  const session = getAuthSessionVersion();
  const useSessionToken = !skipAuth && !headers.has("Authorization");
  const usedToken = useSessionToken ? getAccessToken() : null;
  if (usedToken) headers.set("Authorization", `Bearer ${usedToken}`);

  const url = buildUrl(path, query);
  let response: Response;

  try {
    response = await fetch(url, {
      method,
      headers,
      body: body !== undefined ? JSON.stringify(body) : undefined,
      signal,
    });
  } catch (error) {
    if (
      signal?.aborted ||
      (error instanceof Error && error.name === "AbortError")
    ) {
      throw error;
    }
    throw new ApiError({
      status: 0,
      code: "NETWORK_ERROR",
      message: "서버에 연결할 수 없어요",
      requestId,
      retryable: true,
    });
  }

  signal?.throwIfAborted();

  const isAuthEndpoint =
    path.startsWith("/auth/refresh") || path.startsWith("/auth/login");

  if (
    response.status === 401 &&
    useSessionToken &&
    !skipAuthRefresh &&
    !isAuthEndpoint
  ) {
    const refreshed = await refreshAccessForRequest(session, usedToken);
    signal?.throwIfAborted();
    if (refreshed && session === getAuthSessionVersion()) {
      return sendRequest<T>(path, {
        ...options,
        skipAuthRefresh: true,
      });
    }
  }

  if (!response.ok) {
    let errorBody: unknown = null;
    try {
      errorBody = await response.json();
    } catch {
      errorBody = null;
    }
    const headerRequestId = response.headers.get("X-Request-ID") ?? requestId;
    throw toApiError(response.status, errorBody, headerRequestId);
  }

  options.onResponse?.(response);

  if (response.status === 204) {
    return undefined as T;
  }

  const data = (await response.json()) as T;
  options.onResponseHeaders?.(response.headers);
  if (
    data &&
    typeof data === "object" &&
    "is_mock" in data &&
    (data as Record<string, unknown>).is_mock === true
  ) {
    markMockDataDetected();
  }

  return data;
}

export function apiGet<T>(
  path: string,
  options?: Omit<ApiRequestOptions, "method" | "body">,
): Promise<T> {
  return apiFetch<T>(path, { ...options, method: "GET" });
}

export function apiPost<T>(
  path: string,
  body?: unknown,
  options?: Omit<ApiRequestOptions, "method" | "body">,
): Promise<T> {
  return apiFetch<T>(path, { ...options, method: "POST", body });
}

export function apiPut<T>(
  path: string,
  body?: unknown,
  options?: Omit<ApiRequestOptions, "method" | "body">,
): Promise<T> {
  return apiFetch<T>(path, { ...options, method: "PUT", body });
}

export function apiPatch<T>(
  path: string,
  body?: unknown,
  options?: Omit<ApiRequestOptions, "method" | "body">,
): Promise<T> {
  return apiFetch<T>(path, { ...options, method: "PATCH", body });
}

export function apiDelete<T = void>(
  path: string,
  options?: Omit<ApiRequestOptions, "method">,
): Promise<T> {
  return apiFetch<T>(path, { ...options, method: "DELETE" });
}

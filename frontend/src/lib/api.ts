/**
 * Centralised API client.
 *
 *  - attaches `Authorization: Bearer <access token>` to every request
 *  - sends the httpOnly refresh cookie (`credentials: "include"`)
 *  - on 401 re-authenticates exactly once (initData first, then cookie rotation)
 *    and replays the request; a second 401 emits a "session ended" event
 *  - never stores tokens in web storage
 */
import { deviceLabel, getInitData, getStartParam } from "./telegram";
import { clearAccessToken, getAccessToken, getSessionId, setAccessToken } from "./tokenStore";
import type { ApiErrorPayload, AuthResponse, TokenPair } from "./types";

const API_BASE = (import.meta.env.VITE_API_BASE_URL as string | undefined) ?? "/api/v1";

export class ApiError extends Error {
  code: string;
  status: number;
  details?: Record<string, unknown> | null;

  constructor(status: number, payload: ApiErrorPayload) {
    super(payload?.message || "Xatolik yuz berdi");
    this.name = "ApiError";
    this.status = status;
    this.code = payload?.code || "error";
    this.details = payload?.details ?? null;
  }
}

type SessionEndedListener = (reason: "expired" | "invalid") => void;
const sessionEndedListeners = new Set<SessionEndedListener>();

export function onSessionEnded(listener: SessionEndedListener): () => void {
  sessionEndedListeners.add(listener);
  return () => sessionEndedListeners.delete(listener);
}

function emitSessionEnded(reason: "expired" | "invalid"): void {
  clearAccessToken();
  sessionEndedListeners.forEach((listener) => listener(reason));
}

let refreshPromise: Promise<boolean> | null = null;

/**
 * Tracks initData strings we already exchanged for a session.
 *
 * A Telegram WebApp hands the *same* `initData` string to the page on every
 * cold start, and the backend's replay guard fingerprints the whole payload.
 * Re-posting an identical string is therefore pointless (and was the reason
 * users saw "sessiya tugadi"): we rotate the cookie instead.
 */
const consumedInitData = new Set<string>();

async function reauthenticate(): Promise<boolean> {
  if (refreshPromise) return refreshPromise;

  refreshPromise = (async () => {
    // 1) Preferred: rotate the httpOnly refresh cookie. It never leaves JS,
    //    survives an access-token expiry, and works even inside the Telegram
    //    iframe (SameSite=None; Secure on HTTPS).
    try {
      const response = await fetch(`${API_BASE}/auth/refresh`, {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({}),
      });
      if (response.ok) {
        const data = (await response.json()) as TokenPair;
        if (data.access_token) {
          setAccessToken(data.access_token, data.session_id ?? null);
          return true;
        }
      }
    } catch {
      /* fall through to initData */
    }

    // 2) Fallback: exchange a *fresh* initData string (first open, or after a
    //    logout). Skipped when this exact payload was already used.
    const initData = getInitData();
    if (initData && !consumedInitData.has(initData)) {
      consumedInitData.add(initData);
      try {
        const response = await fetch(`${API_BASE}/auth/telegram`, {
          method: "POST",
          credentials: "include",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            initData,
            device_name: deviceLabel(),
            referral_code: getStartParam() ?? undefined,
          }),
        });
        if (response.ok) {
          const data = (await response.json()) as AuthResponse;
          setAccessToken(data.tokens.access_token, data.tokens.session_id ?? null);
          return true;
        }
      } catch {
        /* nothing left to try */
      }
    }

    return false;
  })();

  try {
    return await refreshPromise;
  } finally {
    refreshPromise = null;
  }
}


// ---------------------------------------------------------------------------
// request core
// ---------------------------------------------------------------------------
interface RequestOptions {
  method?: "GET" | "POST" | "PATCH" | "PUT" | "DELETE";
  body?: unknown;
  query?: Record<string, string | number | boolean | null | undefined>;
  headers?: Record<string, string>;
  formData?: FormData;
  retryOn401?: boolean;
  signal?: AbortSignal;
}

function buildUrl(path: string, query?: RequestOptions["query"]): string {
  const url = `${API_BASE}${path}`;
  if (!query) return url;
  const params = new URLSearchParams();
  Object.entries(query).forEach(([key, value]) => {
    if (value !== undefined && value !== null && value !== "") params.set(key, String(value));
  });
  const qs = params.toString();
  return qs ? `${url}?${qs}` : url;
}

export async function apiRequest<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const { method = "GET", body, query, headers = {}, formData, retryOn401 = true, signal } = options;

  const requestHeaders: Record<string, string> = { Accept: "application/json", ...headers };
  const token = getAccessToken();
  if (token) requestHeaders.Authorization = `Bearer ${token}`;
  if (!formData && body !== undefined) requestHeaders["Content-Type"] = "application/json";

  const response = await fetch(buildUrl(path, query), {
    method,
    credentials: "include",
    headers: requestHeaders,
    body: formData ? formData : body !== undefined ? JSON.stringify(body) : undefined,
    signal,
  });

  // The backend hides auth failures as a uniform 404 (Layer 4), so a missing
  // session surfaces as 404 — not 401. Treating only 401 as "try to recover"
  // meant every expired access token produced a "session ended" screen.
  // 401 and 404 are both retried exactly once.
  const looksUnauthenticated = response.status === 401 || response.status === 404;

  if (looksUnauthenticated && retryOn401) {
    const recovered = await reauthenticate();
    if (recovered) {
      return apiRequest<T>(path, { ...options, retryOn401: false });
    }
    // Only now is the session genuinely gone.
    emitSessionEnded(getSessionId() === null ? "invalid" : "expired");
    throw new ApiError(response.status, {
      code: "unauthorized",
      message: "Sessiya tugadi. Qayta kiring.",
    });
  }

  if (!response.ok) {
    let payload: ApiErrorPayload = { code: "error", message: "Xatolik yuz berdi" };
    try {
      payload = (await response.json()) as ApiErrorPayload;
    } catch {
      /* non-JSON error body */
    }
    throw new ApiError(response.status, payload);
  }

  if (response.status === 204) return undefined as T;
  const contentType = response.headers.get("content-type") || "";
  if (!contentType.includes("application/json")) return (await response.text()) as unknown as T;
  return (await response.json()) as T;
}

export const api = {
  get: <T>(path: string, query?: RequestOptions["query"]) => apiRequest<T>(path, { query }),
  post: <T>(path: string, body?: unknown) => apiRequest<T>(path, { method: "POST", body }),
  patch: <T>(path: string, body?: unknown) => apiRequest<T>(path, { method: "PATCH", body }),
  del: <T>(path: string) => apiRequest<T>(path, { method: "DELETE" }),
  upload: <T>(path: string, formData: FormData) => apiRequest<T>(path, { method: "POST", formData }),
};

export function mediaUrl(path?: string | null): string | null {
  if (!path) return null;
  if (/^https?:\/\//i.test(path)) return path;
  return path.startsWith("/") ? path : `/${path}`;
}

export function formatMoney(amount: number): string {
  return `${new Intl.NumberFormat("ru-RU").format(amount)} so'm`;
}

export function formatDuration(seconds?: number | null): string {
  if (!seconds || seconds <= 0) return "";
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  return h > 0 ? `${h} soat ${m} daq` : `${m} daq`;
}

export { API_BASE };


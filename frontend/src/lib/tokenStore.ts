/**
 * In-memory access-token store.
 *
 * The access token deliberately never touches localStorage/sessionStorage:
 * anything persisted is readable by XSS. The long-lived refresh token lives in
 * an httpOnly cookie controlled by the backend, so a reload simply re-authenticates
 * with Telegram initData or rotates the cookie.
 */

let accessToken: string | null = null;
let sessionId: number | null = null;

type Listener = (token: string | null) => void;
const listeners = new Set<Listener>();

export function getAccessToken(): string | null {
  return accessToken;
}

export function getSessionId(): number | null {
  return sessionId;
}

export function setAccessToken(token: string | null, sid: number | null = null): void {
  accessToken = token;
  sessionId = sid;
  listeners.forEach((listener) => listener(accessToken));
}

export function clearAccessToken(): void {
  setAccessToken(null, null);
}

export function onTokenChange(listener: Listener): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export const TOKEN_STORAGE_KEY = "__kinobot_token_never_persisted__";

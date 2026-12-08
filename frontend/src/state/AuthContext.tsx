/**
 * Authentication state.
 *
 * Boot flow: Telegram WebApp ready -> read initData -> POST /auth/telegram.
 * If initData is empty (plain browser) no API call is made at all: the app renders
 * the "open in Telegram" gate. The access token lives only in memory.
 */
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";

import { ApiError, api } from "../lib/api";
import { onSessionEnded } from "../lib/api";
import {
  deviceLabel,
  getInitData,
  getStartParam,
  getTelegramUser,
  initTelegramApp,
  isTelegramEnvironment,
} from "../lib/telegram";
import { clearAccessToken, getAccessToken, setAccessToken } from "../lib/tokenStore";
import type { AuthResponse, SubscriptionInfo, TokenPair, UserOut } from "../lib/types";

type AuthStatus = "loading" | "ready" | "not-telegram" | "error" | "session-ended";

interface AuthContextValue {
  status: AuthStatus;
  user: UserOut | null;
  subscription: SubscriptionInfo | null;
  error: string | null;
  isTelegram: boolean;
  refreshProfile: () => Promise<void>;
  retry: () => Promise<void>;
  closeSessionNotice?: () => void;
}

const AuthContext = createContext<AuthContextValue | undefined>(undefined);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [status, setStatus] = useState<AuthStatus>("loading");
  const [user, setUser] = useState<UserOut | null>(null);
  const [subscription, setSubscription] = useState<SubscriptionInfo | null>(null);
  const [error, setError] = useState<string | null>(null);
  const bootstrapped = useRef(false);

  const authenticate = useCallback(async () => {
    const initData = getInitData();
    if (!initData) {
      setStatus("not-telegram");
      return;
    }

    setStatus("loading");
    setError(null);
    try {
      // Try the existing session first (cookie). A WebApp cold start re-uses
      // the very same initData string, and the backend's replay guard would
      // reject it — so a silent refresh is both cheaper and correct.
      try {
        const refreshed = await api.post<TokenPair>("/auth/refresh", {});
        if (refreshed?.access_token) {
          setAccessToken(refreshed.access_token, refreshed.session_id ?? null);
          const me = await api.get<AuthResponse>("/auth/me");
          setUser(me.user);
          setSubscription(me.subscription);
          setStatus("ready");
          return;
        }
      } catch {
        // no usable cookie -> fall through to initData
      }

      const data = await api.post<AuthResponse>("/auth/telegram", {
        initData,
        device_name: deviceLabel(),
        referral_code: getStartParam() ?? undefined,
      });
      setAccessToken(data.tokens.access_token, data.tokens.session_id ?? null);
      setUser(data.user);
      setSubscription(data.subscription);
      setStatus("ready");
    } catch (err) {
      const message =
        err instanceof ApiError ? err.message : "Ulanishda xatolik. Internetni tekshiring.";
      setError(message);
      setStatus("error");
    }
  }, []);

  const refreshProfile = useCallback(async () => {
    if (!getAccessToken()) return;
    const data = await api.get<AuthResponse>("/auth/me");
    setUser(data.user);
    setSubscription(data.subscription);
  }, []);

  // Boot: Telegram SDK ready + first authentication attempt.
  useEffect(() => {
    if (bootstrapped.current) return;
    bootstrapped.current = true;

    initTelegramApp();
    if (!isTelegramEnvironment()) {
      setStatus("not-telegram");
      return;
    }
    void authenticate();
  }, [authenticate]);

  // A second 401 means the session is gone for good.
  useEffect(
    () =>
      onSessionEnded(() => {
        clearAccessToken();
        setUser(null);
        setStatus("session-ended");
      }),
    [],
  );

  const retry = useCallback(async () => {
    clearAccessToken();
    await authenticate();
  }, [authenticate]);

  const value = useMemo<AuthContextValue>(
    () => ({
      status,
      user,
      subscription,
      error,
      isTelegram: isTelegramEnvironment() && Boolean(getTelegramUser()),
      refreshProfile,
      retry,
    }),
    [status, user, subscription, error, refreshProfile, retry],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const context = useContext(AuthContext);
  if (!context) throw new Error("useAuth must be used inside <AuthProvider>");
  return context;
}

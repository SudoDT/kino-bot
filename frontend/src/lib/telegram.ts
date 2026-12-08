/**
 * Telegram WebApp SDK bridge.
 *
 * The app only trusts identity that comes from `Telegram.WebApp.initData`,
 * which the backend verifies with the bot token. When the page is opened in a
 * plain browser this string is empty, so the app shows the "open in Telegram"
 * gate and never calls the API.
 */

export interface TelegramUser {
  id: number;
  first_name?: string;
  last_name?: string;
  username?: string;
  language_code?: string;
  photo_url?: string;
  is_premium?: boolean;
}

interface TelegramWebApp {
  initData: string;
  initDataUnsafe: { user?: TelegramUser; start_param?: string };
  colorScheme: "light" | "dark";
  themeParams: Record<string, string>;
  isExpanded: boolean;
  viewportHeight: number;
  ready: () => void;
  expand: () => void;
  close: () => void;
  enableClosingConfirmation?: () => void;
  setHeaderColor?: (color: string) => void;
  setBackgroundColor?: (color: string) => void;
  openLink?: (url: string, options?: { try_instant_view?: boolean }) => void;
  openTelegramLink?: (url: string) => void;
  showAlert?: (message: string) => void;
  HapticFeedback?: {
    impactOccurred: (style: "light" | "medium" | "heavy" | "rigid" | "soft") => void;
    notificationOccurred: (type: "error" | "success" | "warning") => void;
    selectionChanged: () => void;
  };
  BackButton?: { show: () => void; hide: () => void; onClick: (cb: () => void) => void };
  MainButton?: {
    text: string;
    show: () => void;
    hide: () => void;
    setText: (text: string) => void;
    onClick: (cb: () => void) => void;
    offClick: (cb: () => void) => void;
  };
}

declare global {
  interface Window {
    Telegram?: { WebApp?: TelegramWebApp };
  }
}

export function getWebApp(): TelegramWebApp | null {
  return window.Telegram?.WebApp ?? null;
}

/** Raw signed initData — the only value the backend trusts. */
export function getInitData(): string {
  return getWebApp()?.initData ?? "";
}

export function isTelegramEnvironment(): boolean {
  const app = getWebApp();
  return Boolean(app && app.initData && app.initData.length > 0);
}

export function getTelegramUser(): TelegramUser | null {
  return getWebApp()?.initDataUnsafe?.user ?? null;
}

export function getStartParam(): string | null {
  const params = new URLSearchParams(window.location.search);
  const fromQuery = params.get("ref") || params.get("start_param");
  return fromQuery || getWebApp()?.initDataUnsafe?.start_param || null;
}

export function haptic(type: "success" | "error" | "warning" = "success"): void {
  getWebApp()?.HapticFeedback?.notificationOccurred(type);
}

export function openLink(url: string): void {
  const app = getWebApp();
  if (app?.openLink) {
    app.openLink(url);
  } else {
    window.open(url, "_blank", "noopener,noreferrer");
  }
}

/** Call once on boot: tells Telegram the app is ready and expands to full height. */
export function initTelegramApp(): void {
  const app = getWebApp();
  if (!app) return;
  try {
    app.ready();
    app.expand();
    app.setHeaderColor?.("#07070a");
    app.setBackgroundColor?.("#07070a");
    app.enableClosingConfirmation?.();
  } catch {
    // Older clients may lack some methods — ignore.
  }
}

export function deviceLabel(): string {
  const ua = navigator.userAgent;
  const platform = /android/i.test(ua)
    ? "Android"
    : /iphone|ipad|ipod/i.test(ua)
      ? "iOS"
      : /windows/i.test(ua)
        ? "Windows"
        : /mac/i.test(ua)
          ? "macOS"
          : "Web";
  return `Telegram WebApp · ${platform}`;
}

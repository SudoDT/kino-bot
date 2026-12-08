import { getWebApp } from "../lib/telegram";

interface Props {
  botUsername?: string;
  supportUrl?: string;
}

/**
 * Shown when the WebApp URL is opened outside Telegram (empty initData).
 * No API request is attempted from here — the backend would reject it anyway.
 */
export default function TelegramGate({ botUsername, supportUrl }: Props) {
  const botLink = botUsername ? `https://t.me/${botUsername.replace(/^@/, "")}` : null;

  const open = (url: string) => {
    const app = getWebApp();
    if (app?.openTelegramLink) app.openTelegramLink(url);
    else window.location.href = url;
  };

  return (
    <div className="relative flex min-h-screen items-center justify-center overflow-hidden px-5">
      <div className="pointer-events-none absolute inset-0 bg-[radial-gradient(circle_at_50%_-10%,rgba(244,63,94,0.28),transparent_55%)]" />
      <div className="relative w-full max-w-md animate-slide-up text-center">
        <div className="mx-auto mb-6 flex h-20 w-20 items-center justify-center rounded-3xl bg-brand-600/15 text-4xl shadow-glow ring-1 ring-brand-500/30">
          🎬
        </div>

        <h1 className="font-display text-3xl font-extrabold tracking-tight">KinoBot</h1>
        <p className="mt-2 text-sm text-white/60">
          Onlayn kino va seriallar Telegram ichida ishlaydi
        </p>

        <div className="mt-8 rounded-2xl border border-white/10 bg-ink-850/80 p-6 text-left backdrop-blur">
          <div className="mb-3 flex items-center gap-3">
            <span className="flex h-9 w-9 items-center justify-center rounded-full bg-brand-500/15 text-brand-400">
              i
            </span>
            <h2 className="text-base font-semibold">Ilovani Telegram orqali oching</h2>
          </div>
          <p className="text-sm leading-relaxed text-white/70">
            Bu sahifa faqat Telegram Mini App sifatida ishlaydi. Brauzerdan ochilganda xavfsizlik
            uchun API yopiq bo'ladi va hech qanday ma'lumot ko'rsatilmaydi.
          </p>

          <ol className="mt-4 space-y-2 text-sm text-white/60">
            <li className="flex gap-2">
              <span className="text-brand-400">1.</span> Telegram'da botni oching
            </li>
            <li className="flex gap-2">
              <span className="text-brand-400">2.</span> «Kino ko'rish» tugmasini bosing
            </li>
          </ol>
        </div>

        <div className="mt-6 space-y-3">
          {botLink && (
            <button
              type="button"
              onClick={() => open(botLink)}
              className="w-full rounded-xl bg-brand-600 px-5 py-3.5 font-semibold text-white shadow-glow transition hover:bg-brand-500 active:scale-[0.99]"
            >
              Telegram'da ochish
            </button>
          )}
          {supportUrl && (
            <a
              href={supportUrl}
              className="block w-full rounded-xl border border-white/10 px-5 py-3 text-sm font-medium text-white/70 transition hover:bg-white/5"
            >
              Yordam kerakmi?
            </a>
          )}
        </div>

        <p className="mt-6 text-xs text-white/35">© KinoBot · Xavfsiz Telegram autentifikatsiyasi</p>
      </div>
    </div>
  );
}

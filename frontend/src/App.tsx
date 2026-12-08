import { Link, Navigate, Route, Routes } from "react-router-dom";

import BottomNav from "./components/BottomNav";
import { FullScreenLoader, SessionEnded } from "./components/Feedback";
import TelegramGate from "./components/TelegramGate";
import { useAuth } from "./state/AuthContext";
import CatalogPage from "./pages/CatalogPage";
import FavoritesPage from "./pages/FavoritesPage";
import HomePage from "./pages/HomePage";
import MoviePage from "./pages/MoviePage";
import ProfilePage from "./pages/ProfilePage";
import SearchPage from "./pages/SearchPage";
import SeriesPage from "./pages/SeriesPage";
import SubscriptionPage from "./pages/SubscriptionPage";
import WalletPage from "./pages/WalletPage";

export default function App() {
  const { status, retry } = useAuth();

  // The API is Telegram-only: outside Telegram nothing is rendered except the gate.
  if (status === "not-telegram") {
    return (
      <TelegramGate
        botUsername={import.meta.env.VITE_BOT_USERNAME as string | undefined}
        supportUrl={import.meta.env.VITE_SUPPORT_URL as string | undefined}
      />
    );
  }

  if (status === "loading") return <FullScreenLoader label="Telegram tekshirilmoqda..." />;
  if (status === "session-ended") return <SessionEnded onRetry={() => void retry()} />;
  if (status === "error") return <SessionEnded onRetry={() => void retry()} />;

  return (
    <div className="min-h-screen pb-20">
      <header className="safe-top sticky top-0 z-40 border-b border-white/[0.06] bg-ink-950/90 backdrop-blur-xl">
        <div className="mx-auto flex w-full max-w-6xl items-center gap-3 px-4 py-2.5">
          <Link to="/" className="flex shrink-0 items-center gap-2">
            <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-brand-500 text-base font-black text-ink-950">
              K
            </span>
            <span className="font-display text-[15px] font-extrabold tracking-tight text-white">
              Kino<span className="text-brand-400">Bot</span>
            </span>
          </Link>

          <Link
            to="/search"
            className="ml-auto flex items-center gap-2 rounded-full border border-white/10 bg-white/[0.05] px-3 py-1.5 text-xs text-white/45 transition hover:border-white/20 hover:text-white/70"
          >
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2} className="h-3.5 w-3.5">
              <circle cx="11" cy="11" r="7" />
              <path d="M20 20l-4.5-4.5" strokeLinecap="round" />
            </svg>
            Qidirish
          </Link>

          <Link
            to="/favorites"
            aria-label="Sevimlilar"
            className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-white/50 transition hover:bg-white/[0.07] hover:text-brand-400"
          >
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.9} className="h-[18px] w-[18px]">
              <path d="M12 20s-7-4.35-7-9.5A4.5 4.5 0 0 1 12 7a4.5 4.5 0 0 1 7 3.5C19 15.65 12 20 12 20z" strokeLinejoin="round" />
            </svg>
          </Link>

          <Link
            to="/profile"
            aria-label="Profil"
            className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-white/[0.07] text-white/70 transition hover:bg-white/10"
          >
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.9} className="h-[17px] w-[17px]">
              <circle cx="12" cy="8" r="3.6" />
              <path d="M4.5 20c0-3.6 3.4-5.5 7.5-5.5s7.5 1.9 7.5 5.5" strokeLinecap="round" />
            </svg>
          </Link>
        </div>
      </header>

      <main className="mx-auto w-full max-w-6xl px-4">
        <Routes>
          <Route path="/" element={<HomePage />} />
          <Route path="/movies" element={<CatalogPage kind="movie" />} />
          <Route path="/series" element={<CatalogPage kind="series" />} />
          <Route path="/movie/:slug" element={<MoviePage />} />
          <Route path="/series/:slug" element={<SeriesPage />} />
          <Route path="/search" element={<SearchPage />} />
          <Route path="/favorites" element={<FavoritesPage />} />
          <Route path="/subscription" element={<SubscriptionPage />} />
          <Route path="/wallet" element={<WalletPage />} />
          <Route path="/profile" element={<ProfilePage />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </main>
      <BottomNav />
    </div>
  );
}


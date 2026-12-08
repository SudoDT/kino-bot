import { useEffect, useState } from "react";
import { Link } from "react-router-dom";

import { ErrorState, Spinner } from "../components/Feedback";
import { api, formatMoney } from "../lib/api";
import { haptic } from "../lib/telegram";
import { useAuth } from "../state/AuthContext";
import type { NotificationItem, Paginated, ProfileResponse } from "../lib/types";

export default function ProfilePage() {
  const { user, refreshProfile } = useAuth();
  const [profile, setProfile] = useState<ProfileResponse | null>(null);
  const [notifications, setNotifications] = useState<NotificationItem[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<number | null>(null);
  const [copied, setCopied] = useState(false);

  const load = () => {
    Promise.all([
      api.get<ProfileResponse>("/profile"),
      api.get<Paginated<NotificationItem>>("/profile/notifications", { page_size: 5 }),
    ])
      .then(([profileData, notifPage]) => {
        setProfile(profileData);
        setNotifications(notifPage.items);
      })
      .catch((err: Error) => setError(err.message));
  };

  useEffect(load, []);

  const revokeDevice = async (sessionId: number) => {
    setBusyId(sessionId);
    try {
      await api.del(`/auth/devices/${sessionId}`);
      haptic("success");
      load();
      await refreshProfile();
    } catch {
      haptic("error");
    } finally {
      setBusyId(null);
    }
  };

  const copyReferral = async () => {
    if (!profile) return;
    try {
      await navigator.clipboard.writeText(profile.referral_link);
      setCopied(true);
      haptic("success");
      window.setTimeout(() => setCopied(false), 2000);
    } catch {
      setCopied(false);
    }
  };

  if (error) {
    return (
      <div className="py-10">
        <ErrorState message={error} onRetry={load} />
      </div>
    );
  }

  if (!profile) {
    return (
      <div className="py-10">
        <Spinner label="Profil yuklanmoqda..." />
      </div>
    );
  }

  const displayName = user?.full_name || user?.telegram_username || `user#${profile.user.id}`;

  return (
    <div className="space-y-5 py-4">
      <header className="card-surface flex items-center gap-4 p-4">
        <div className="flex h-14 w-14 items-center justify-center rounded-full bg-brand-600/20 text-2xl">
          👤
        </div>
        <div className="min-w-0 flex-1">
          <h1 className="truncate font-display text-lg font-bold">{displayName}</h1>
          <p className="text-xs text-white/45">
            {profile.telegram_linked ? "Telegram ulangan ✓" : "Telegram ulanmagan"}
            {user?.telegram_id ? ` · ID ${user.telegram_id}` : ""}
          </p>
        </div>
      </header>

      <section className="grid grid-cols-2 gap-3">
        <div className="card-surface p-3">
          <p className="text-[11px] text-white/45">Tarif</p>
          <p className="mt-1 font-semibold uppercase">{profile.subscription.plan}</p>
          {profile.subscription.days_left !== null && profile.subscription.days_left !== undefined && (
            <p className="text-[11px] text-white/40">{profile.subscription.days_left} kun qoldi</p>
          )}
        </div>
        <div className="card-surface p-3">
          <p className="text-[11px] text-white/45">Balans</p>
          <p className="mt-1 font-semibold">{formatMoney(profile.user.balance)}</p>
          <Link to="/wallet" className="text-[11px] text-brand-400">
            To'ldirish →
          </Link>
        </div>
      </section>

      <DeviceList
        profile={profile}
        busyId={busyId}
        onRevoke={(id) => void revokeDevice(id)}
      />

      <ReferralCard profile={profile} copied={copied} onCopy={() => void copyReferral()} />

      <NotificationList
        items={notifications}
        onMarkRead={() => void api.post("/profile/notifications/read").then(() => load())}
      />

      <AccountActions
        supportUrl={import.meta.env.VITE_SUPPORT_URL as string | undefined}
        onLogout={() =>
          void api.post("/auth/logout").then(() => {
            haptic("warning");
            window.location.reload();
          })
        }
      />
    </div>
  );
}


function DeviceList({
  profile,
  busyId,
  onRevoke,
}: {
  profile: ProfileResponse;
  busyId: number | null;
  onRevoke: (id: number) => void;
}) {
  return (
    <section className="card-surface p-4">
      <div className="mb-2 flex items-center justify-between">
        <h2 className="text-sm font-semibold text-white/80">Qurilmalar</h2>
        <span className="text-xs text-white/45">
          {profile.devices.active}/{profile.devices.limit} faol
        </span>
      </div>
      <div className="space-y-2">
        {profile.devices.sessions.map((session) => (
          <div key={session.id} className="flex items-center justify-between rounded-xl bg-ink-800 p-2.5">
            <div className="min-w-0">
              <p className="truncate text-sm text-white/80">
                {session.device_name}
                {session.is_current ? " · shu qurilma" : ""}
              </p>
              <p className="text-[11px] text-white/35">
                {session.last_activity_at
                  ? new Date(session.last_activity_at).toLocaleString("uz-UZ")
                  : "—"}
                {session.ip_address ? ` · ${session.ip_address}` : ""}
              </p>
            </div>
            <button
              type="button"
              onClick={() => onRevoke(session.id)}
              disabled={busyId === session.id || session.is_current}
              className="shrink-0 rounded-lg bg-red-500/10 px-2.5 py-1.5 text-[11px] text-red-300 disabled:opacity-40"
            >
              {busyId === session.id ? "..." : "Chiqarish"}
            </button>
          </div>
        ))}
      </div>
    </section>
  );
}

function ReferralCard({
  profile,
  copied,
  onCopy,
}: {
  profile: ProfileResponse;
  copied: boolean;
  onCopy: () => void;
}) {
  return (
    <section className="card-surface p-4">
      <h2 className="mb-2 text-sm font-semibold text-white/80">Referal</h2>
      <p className="text-xs text-white/45">Do'stlaringizni taklif qiling — har biri uchun bonus oling.</p>
      <div className="mt-2 flex items-center gap-2">
        <input value={profile.referral_link} readOnly className="input-field text-xs" />
        <button type="button" onClick={onCopy} className="btn-secondary px-3 py-2 text-xs">
          {copied ? "✓" : "Nusxa"}
        </button>
      </div>
      <div className="mt-2 flex gap-4 text-xs text-white/50">
        <span>Taklif qilingan: {profile.referral_count}</span>
        <span>Bonus: {formatMoney(profile.referral_earned)}</span>
      </div>
    </section>
  );
}

function NotificationList({
  items,
  onMarkRead,
}: {
  items: NotificationItem[];
  onMarkRead: () => void;
}) {
  if (items.length === 0) return null;
  return (
    <section className="card-surface p-4">
      <div className="mb-2 flex items-center justify-between">
        <h2 className="text-sm font-semibold text-white/80">Bildirishnomalar</h2>
        <button type="button" onClick={onMarkRead} className="text-[11px] text-brand-400">
          O'qilgan
        </button>
      </div>
      <div className="space-y-2">
        {items.map((item) => (
          <div
            key={item.id}
            className={`rounded-xl p-2.5 ${item.is_read ? "bg-ink-800/60" : "bg-ink-800"}`}
          >
            <p className="text-sm text-white/85">{item.title}</p>
            <p className="mt-0.5 text-[11px] text-white/45">{item.body}</p>
          </div>
        ))}
      </div>
    </section>
  );
}

function AccountActions({
  onLogout,
  supportUrl,
}: {
  onLogout: () => void;
  supportUrl?: string;
}) {
  return (
    <>
      <section className="grid grid-cols-2 gap-3">
        <Link to="/favorites" className="card-surface p-3 text-center text-sm">
          ♥ Sevimlilar
        </Link>
        <Link to="/subscription" className="card-surface p-3 text-center text-sm">
          💳 Tariflar
        </Link>
      </section>

      {supportUrl && (
        <a href={supportUrl} className="btn-secondary w-full text-sm">
          Yordam / Qo'llab-quvvatlash
        </a>
      )}

      <button
        type="button"
        onClick={onLogout}
        className="w-full rounded-xl border border-red-500/20 bg-red-500/5 px-4 py-3 text-sm text-red-300"
      >
        Chiqish
      </button>
    </>
  );
}


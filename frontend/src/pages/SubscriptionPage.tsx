import { useEffect, useState } from "react";

import { ErrorState, Spinner } from "../components/Feedback";
import { api, formatMoney } from "../lib/api";
import { haptic } from "../lib/telegram";
import { useAuth } from "../state/AuthContext";
import type { Plan, SubscriptionOut } from "../lib/types";

const DURATIONS = [30, 60, 90, 180, 365];

export default function SubscriptionPage() {
  const { subscription, user, refreshProfile } = useAuth();
  const [plans, setPlans] = useState<Plan[]>([]);
  const [active, setActive] = useState<SubscriptionOut | null>(null);
  const [duration, setDuration] = useState(30);
  const [busy, setBusy] = useState<string | null>(null);
  const [message, setMessage] = useState<{ type: "ok" | "error"; text: string } | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    Promise.all([
      api.get<Plan[]>("/plans"),
      api.get<SubscriptionOut | null>("/subscription").catch(() => null),
    ])
      .then(([planList, sub]) => {
        setPlans(planList);
        setActive(sub);
      })
      .catch((err: Error) => setError(err.message));
  }, []);

  const priceFor = (plan: Plan) =>
    plan.prices.find((item) => item.duration_days === duration)?.price ?? 0;

  const buy = async (plan: Plan) => {
    setBusy(plan.code);
    setMessage(null);
    try {
      const sub = await api.post<SubscriptionOut>("/subscription/buy", {
        plan_code: plan.code,
        duration_days: duration,
      });
      setActive(sub);
      await refreshProfile();
      haptic("success");
      setMessage({ type: "ok", text: `${sub.plan_name ?? plan.name_uz} faollashtirildi ✅` });
    } catch (err) {
      haptic("error");
      setMessage({ type: "error", text: err instanceof Error ? err.message : "Xatolik" });
    } finally {
      setBusy(null);
    }
  };

  if (error) {
    return (
      <div className="py-10">
        <ErrorState message={error} />
      </div>
    );
  }

  if (plans.length === 0) {
    return (
      <div className="py-10">
        <Spinner label="Tariflar yuklanmoqda..." />
      </div>
    );
  }

  return (
    <div className="space-y-5 py-4">
      <header>
        <h1 className="font-display text-xl font-bold">Tariflar</h1>
        <p className="mt-1 text-xs text-white/50">
          Balans: <span className="text-white/80">{formatMoney(user?.balance ?? 0)}</span>
          {subscription?.is_active && subscription.expires_at && (
            <> · Amal qiladi: {new Date(subscription.expires_at).toLocaleDateString("uz-UZ")}</>
          )}
        </p>
      </header>

      <div className="flex gap-2 overflow-x-auto pb-1 no-scrollbar">
        {DURATIONS.map((days) => (
          <button
            key={days}
            type="button"
            onClick={() => setDuration(days)}
            className={`chip shrink-0 border ${
              duration === days
                ? "border-brand-500 bg-brand-600/20 text-brand-300"
                : "border-white/10 bg-white/5 text-white/60"
            }`}
          >
            {days} kun
          </button>
        ))}
      </div>

      {message && (
        <div
          className={`rounded-xl border p-3 text-sm ${
            message.type === "ok"
              ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-300"
              : "border-red-500/30 bg-red-500/10 text-red-300"
          }`}
        >
          {message.text}
        </div>
      )}

      <PlanList
        plans={plans}
        duration={duration}
        activeCode={active?.status === "active" ? active.plan_code : null}
        busy={busy}
        priceFor={priceFor}
        onBuy={buy}
      />

      <p className="text-center text-[11px] text-white/35">
        To'lov balansdan yechiladi · Minimal muddat: 30 kun (Basic/Pro)
      </p>
    </div>
  );
}

function PlanList({
  plans,
  duration,
  activeCode,
  busy,
  priceFor,
  onBuy,
}: {
  plans: Plan[];
  duration: number;
  activeCode: string | null;
  busy: string | null;
  priceFor: (plan: Plan) => number;
  onBuy: (plan: Plan) => Promise<void>;
}) {
  return (
    <div className="space-y-3">
      {plans.map((plan) => {
        const current = activeCode === plan.code;
        return (
          <div
            key={plan.id}
            className={`card-surface p-4 ${plan.code === "pro" ? "border-gold/30 bg-gold/[0.04]" : ""} ${
              current ? "ring-1 ring-brand-500/40" : ""
            }`}
          >
            <div className="flex items-start justify-between">
              <div>
                <h2 className="font-display text-lg font-bold">
                  {plan.name_uz}
                  {plan.code === "pro" && <span className="ml-2 text-xs text-gold">ENG YAXSHI</span>}
                </h2>
                <p className="mt-0.5 text-xs text-white/50">{plan.description_uz}</p>
              </div>
              {current && (
                <span className="rounded-full bg-brand-600/20 px-2 py-1 text-[10px] font-semibold text-brand-300">
                  FAOL
                </span>
              )}
            </div>

            <ul className="mt-3 space-y-1 text-xs text-white/60">
              <li>• Sifat: {plan.allowed_qualities.join(", ")}</li>
              <li>• Qurilmalar: {plan.max_devices} ta</li>
              <li>
                • Reklama: {plan.has_ads ? `${plan.ad_min_seconds}-${plan.ad_max_seconds}s` : "yo'q"}
              </li>
              <li>• Kirish: {plan.allowed_access_levels.join(", ")} kontent</li>
            </ul>

            <div className="mt-4 flex items-center justify-between gap-3">
              <div>
                <p className="text-lg font-bold text-white">
                  {plan.code === "free" ? "Bepul" : formatMoney(priceFor(plan))}
                </p>
                {plan.code !== "free" && <p className="text-[11px] text-white/40">{duration} kun uchun</p>}
              </div>
              <button
                type="button"
                disabled={plan.code === "free" || busy === plan.code || current}
                onClick={() => void onBuy(plan)}
                className="btn-primary px-4 py-2.5 text-sm disabled:opacity-50"
              >
                {current ? "Faol" : busy === plan.code ? "..." : "Sotib olish"}
              </button>
            </div>
          </div>
        );
      })}
    </div>
  );
}


import { useEffect, useRef, useState } from "react";

import { ErrorState, Spinner } from "../components/Feedback";
import { api, formatMoney } from "../lib/api";
import { haptic } from "../lib/telegram";
import { useAuth } from "../state/AuthContext";
import type {
  ManualCard,
  Paginated,
  PaymentInitResponse,
  TransactionOut,
  WalletOut,
} from "../lib/types";

export default function WalletPage() {
  const { refreshProfile } = useAuth();
  const [wallet, setWallet] = useState<WalletOut | null>(null);
  const [transactions, setTransactions] = useState<TransactionOut[]>([]);
  const [cards, setCards] = useState<ManualCard[]>([]);
  const [amount, setAmount] = useState<number>(20000);
  const [receipt, setReceipt] = useState<File | null>(null);
  const [cardId, setCardId] = useState<number | null>(null);
  const [info, setInfo] = useState<PaymentInitResponse | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ type: "ok" | "error"; text: string } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const fileRef = useRef<HTMLInputElement | null>(null);

  const load = () => {
    Promise.all([
      api.get<WalletOut>("/wallet"),
      api.get<Paginated<TransactionOut>>("/wallet/transactions", { page_size: 10 }),
      api.get<ManualCard[]>("/wallet/manual-cards").catch(() => [] as ManualCard[]),
    ])
      .then(([walletData, txPage, cardList]) => {
        setWallet(walletData);
        setTransactions(txPage.items);
        setCards(cardList);
        if (cardList.length > 0) setCardId((current) => current ?? cardList[0].id);
      })
      .catch((err: Error) => setError(err.message));
  };

  useEffect(load, []);

  const startTopup = async () => {
    setBusy(true);
    setMessage(null);
    try {
      const response = await api.post<PaymentInitResponse>("/wallet/topup", {
        amount,
        provider: "manual",
      });
      setInfo(response);
      if (!response.ok) setMessage({ type: "error", text: response.message });
    } catch (err) {
      setMessage({ type: "error", text: err instanceof Error ? err.message : "Xatolik" });
    } finally {
      setBusy(false);
    }
  };

  const submitReceipt = async () => {
    if (!receipt) {
      setMessage({ type: "error", text: "Chek faylini tanlang" });
      return;
    }
    setBusy(true);
    setMessage(null);
    try {
      const form = new FormData();
      form.append("amount", String(amount));
      if (cardId) form.append("card_id", String(cardId));
      form.append("receipt", receipt);

      await api.upload("/wallet/manual-receipt", form);
      haptic("success");
      setMessage({
        type: "ok",
        text: "Chek yuborildi. Admin tasdiqlagach balans qo'shiladi (odatda 30 daqiqa).",
      });
      setReceipt(null);
      if (fileRef.current) fileRef.current.value = "";
      await refreshProfile();
      load();
    } catch (err) {
      haptic("error");
      setMessage({ type: "error", text: err instanceof Error ? err.message : "Xatolik" });
    } finally {
      setBusy(false);
    }
  };

  if (error) {
    return (
      <div className="py-10">
        <ErrorState message={error} onRetry={load} />
      </div>
    );
  }

  if (!wallet) {
    return (
      <div className="py-10">
        <Spinner label="Hamyon yuklanmoqda..." />
      </div>
    );
  }

  return (
    <div className="space-y-5 py-4">
      <h1 className="font-display text-xl font-bold">Hisobni to'ldirish</h1>

      <div className="card-surface p-4">
        <p className="text-xs text-white/50">Joriy balans</p>
        <p className="mt-1 font-display text-2xl font-extrabold">{formatMoney(wallet.balance)}</p>
        {wallet.bonus_balance > 0 && (
          <p className="mt-1 text-xs text-gold">Bonus: {formatMoney(wallet.bonus_balance)}</p>
        )}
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

      <TopupForm
        amount={amount}
        min={wallet.min_topup}
        max={wallet.max_topup}
        cards={cards}
        cardId={cardId}
        reference={info?.reference ?? null}
        busy={busy}
        onAmountChange={setAmount}
        onCardChange={setCardId}
        onStart={() => void startTopup()}
      />

      <section className="card-surface space-y-3 p-4">
        <h2 className="text-sm font-semibold text-white/80">2. Chekni yuklang</h2>
        <input
          ref={fileRef}
          type="file"
          accept="image/jpeg,image/png,image/webp,application/pdf"
          onChange={(event) => setReceipt(event.target.files?.[0] ?? null)}
          className="w-full text-xs text-white/60 file:mr-3 file:rounded-lg file:border-0 file:bg-white/10 file:px-3 file:py-2 file:text-xs file:text-white"
        />
        <p className="text-[11px] text-white/35">JPG, PNG, WEBP yoki PDF · maksimal 8 MB</p>
        <button
          type="button"
          onClick={() => void submitReceipt()}
          disabled={busy || !receipt}
          className="btn-primary w-full text-sm disabled:opacity-50"
        >
          {busy ? "Yuborilmoqda..." : "Chekni yuborish"}
        </button>
      </section>

      <TransactionList items={transactions} />
    </div>
  );
}

function TopupForm({
  amount,
  min,
  max,
  cards,
  cardId,
  reference,
  busy,
  onAmountChange,
  onCardChange,
  onStart,
}: {
  amount: number;
  min: number;
  max: number;
  cards: ManualCard[];
  cardId: number | null;
  reference: string | null;
  busy: boolean;
  onAmountChange: (value: number) => void;
  onCardChange: (value: number) => void;
  onStart: () => void;
}) {
  return (
    <section className="card-surface space-y-3 p-4">
      <h2 className="text-sm font-semibold text-white/80">1. Kartaga to'lov qiling</h2>

      <div className="flex flex-wrap gap-2">
        {[10000, 20000, 50000, 100000, 200000].map((value) => (
          <button
            key={value}
            type="button"
            onClick={() => onAmountChange(value)}
            className={`chip border ${
              amount === value
                ? "border-brand-500 bg-brand-600/20 text-brand-300"
                : "border-white/10 bg-white/5 text-white/60"
            }`}
          >
            {formatMoney(value)}
          </button>
        ))}
      </div>

      <input
        type="number"
        value={amount}
        min={min}
        max={max}
        onChange={(event) => onAmountChange(Number(event.target.value))}
        className="input-field"
        inputMode="numeric"
      />
      <p className="text-[11px] text-white/35">
        Minimal: {formatMoney(min)} · Maksimal: {formatMoney(max)}
      </p>

      {cards.length === 0 ? (
        <p className="text-xs text-white/50">Admin hali karta ma'lumotlarini kiritmagan.</p>
      ) : (
        <div className="space-y-2">
          {cards.map((card) => (
            <button
              key={card.id}
              type="button"
              onClick={() => onCardChange(card.id)}
              className={`w-full rounded-xl border p-3 text-left transition ${
                cardId === card.id
                  ? "border-brand-500/60 bg-brand-600/10"
                  : "border-white/10 bg-ink-800"
              }`}
            >
              <p className="font-mono text-sm tracking-wide">{card.card_number}</p>
              <p className="mt-0.5 text-[11px] text-white/50">
                {card.card_holder}
                {card.bank_name ? ` · ${card.bank_name}` : ""}
              </p>
            </button>
          ))}
        </div>
      )}

      {reference && <p className="text-xs text-white/40">To'lov izohida: {reference}</p>}

      <button
        type="button"
        onClick={onStart}
        disabled={busy || amount < min}
        className="btn-secondary w-full text-sm disabled:opacity-50"
      >
        {busy ? "..." : "To'lovni boshlash"}
      </button>
    </section>
  );
}

function TransactionList({ items }: { items: TransactionOut[] }) {
  return (
    <section>
      <h2 className="mb-2 text-sm font-semibold text-white/80">Tranzaksiyalar</h2>
      {items.length === 0 ? (
        <p className="text-xs text-white/40">Hozircha tranzaksiya yo'q</p>
      ) : (
        <div className="space-y-2">
          {items.map((tx) => (
            <div key={tx.id} className="flex items-center justify-between rounded-xl bg-ink-850 p-3">
              <div>
                <p className="text-sm text-white/80">{tx.description || tx.type}</p>
                <p className="text-[11px] text-white/35">
                  {new Date(tx.created_at).toLocaleString("uz-UZ")}
                </p>
              </div>
              <span
                className={`text-sm font-semibold ${
                  tx.amount > 0 ? "text-emerald-400" : "text-red-400"
                }`}
              >
                {tx.amount > 0 ? "+" : ""}
                {formatMoney(tx.amount)}
              </span>
            </div>
          ))}
        </div>
      )}
    </section>
  );
}


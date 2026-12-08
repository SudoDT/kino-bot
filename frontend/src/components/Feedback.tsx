export function Spinner({ label }: { label?: string }) {
  return (
    <div className="flex flex-col items-center justify-center gap-3 py-10">
      <span className="h-9 w-9 animate-spin rounded-full border-2 border-white/15 border-t-brand-500" />
      {label && <p className="text-sm text-white/50">{label}</p>}
    </div>
  );
}

export function FullScreenLoader({ label = "Yuklanmoqda..." }: { label?: string }) {
  return (
    <div className="flex min-h-screen items-center justify-center bg-ink-950">
      <div className="text-center">
        <div className="mx-auto mb-4 flex h-16 w-16 animate-pulse items-center justify-center rounded-2xl bg-brand-600/15 text-3xl">
          🎬
        </div>
        <Spinner label={label} />
      </div>
    </div>
  );
}

export function SkeletonRow({ count = 6 }: { count?: number }) {
  return (
    <div className="flex gap-3 overflow-hidden">
      {Array.from({ length: count }).map((_, index) => (
        <div
          key={index}
          className="h-64 w-40 shrink-0 animate-pulse rounded-xl bg-ink-800"
          style={{ animationDelay: `${index * 60}ms` }}
        />
      ))}
    </div>
  );
}

export function ErrorState({
  message,
  onRetry,
}: {
  message: string;
  onRetry?: () => void;
}) {
  return (
    <div className="rounded-2xl border border-red-500/20 bg-red-500/5 p-5 text-center">
      <p className="text-sm text-red-300">{message}</p>
      {onRetry && (
        <button
          type="button"
          onClick={onRetry}
          className="mt-3 rounded-lg bg-white/10 px-4 py-2 text-sm font-medium transition hover:bg-white/15"
        >
          Qayta urinish
        </button>
      )}
    </div>
  );
}

export function EmptyState({ title, hint, icon = "🍿" }: { title: string; hint?: string; icon?: string }) {
  return (
    <div className="py-14 text-center">
      <div className="mb-3 text-4xl">{icon}</div>
      <p className="font-medium text-white/80">{title}</p>
      {hint && <p className="mt-1 text-sm text-white/45">{hint}</p>}
    </div>
  );
}

export function SessionEnded({ onRetry }: { onRetry: () => void }) {
  return (
    <div className="flex min-h-screen items-center justify-center px-6">
      <div className="w-full max-w-sm text-center">
        <div className="mx-auto mb-4 text-4xl">🔒</div>
        <h2 className="text-xl font-bold">Sessiya tugadi</h2>
        <p className="mt-2 text-sm text-white/60">
          Xavfsizlik uchun sessiya yopildi. Davom etish uchun qayta kiring.
        </p>
        <button
          type="button"
          onClick={onRetry}
          className="mt-6 w-full rounded-xl bg-brand-600 px-5 py-3 font-semibold transition hover:bg-brand-500"
        >
          Qayta kirish
        </button>
      </div>
    </div>
  );
}

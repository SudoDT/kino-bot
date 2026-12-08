import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";

import { EmptyState, ErrorState } from "../components/Feedback";
import MovieCardView from "../components/MovieCard";
import { api } from "../lib/api";
import type { Genre, Paginated, MovieCard, SeriesCard } from "../lib/types";

interface Props {
  kind: "movie" | "series";
}

export default function CatalogPage({ kind }: Props) {
  const [params, setParams] = useSearchParams();
  const [items, setItems] = useState<(MovieCard | SeriesCard)[]>([]);
  const [genres, setGenres] = useState<Genre[]>([]);
  const [page, setPage] = useState(1);
  const [pages, setPages] = useState(1);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const genre = params.get("genre") ?? "";
  const sort = params.get("sort") ?? "newest";

  useEffect(() => {
    api.get<Genre[]>("/catalog/genres").then(setGenres).catch(() => undefined);
  }, []);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);

    const path = kind === "movie" ? "/catalog/movies" : "/catalog/series";
    api
      .get<Paginated<MovieCard | SeriesCard>>(path, { genre: genre || undefined, sort, page, page_size: 24 })
      .then((data) => {
        if (cancelled) return;
        setItems(data.items);
        setPages(data.pages);
      })
      .catch((err: Error) => !cancelled && setError(err.message))
      .finally(() => !cancelled && setLoading(false));

    return () => {
      cancelled = true;
    };
  }, [kind, genre, sort, page]);

  const update = (key: string, value: string) => {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value);
    else next.delete(key);
    setParams(next, { replace: true });
    setPage(1);
  };

  return (
    <div className="space-y-4 py-4">
      <header className="flex items-center justify-between gap-3">
        <h1 className="font-display text-xl font-extrabold tracking-tight">
          {kind === "movie" ? "Kinolar" : "Seriallar"}
        </h1>
        <select
          value={sort}
          onChange={(event) => update("sort", event.target.value)}
          className="rounded-lg border border-white/10 bg-ink-800 px-2.5 py-1.5 text-[11px] text-white/70 focus:border-brand-500 focus:outline-none"
        >
          <option value="newest">Yangi</option>
          <option value="views">Ommabop</option>
          <option value="rating">Reyting</option>
          <option value="title">Alifbo</option>
        </select>
      </header>

      <div className="flex gap-1.5 overflow-x-auto pb-1 no-scrollbar">
        <button
          type="button"
          onClick={() => update("genre", "")}
          className={`chip shrink-0 border ${
            !genre
              ? "border-brand-500 bg-brand-500 text-ink-950 font-semibold"
              : "border-white/10 bg-white/[0.05] text-white/60 hover:border-white/25"
          }`}
        >
          Barchasi
        </button>
        {genres.map((item) => (
          <button
            key={item.id}
            type="button"
            onClick={() => update("genre", item.slug)}
            className={`chip shrink-0 border ${
              genre === item.slug
                ? "border-brand-500 bg-brand-500 text-ink-950 font-semibold"
                : "border-white/10 bg-white/[0.05] text-white/60 hover:border-white/25"
            }`}
          >
            {item.name_uz}
          </button>
        ))}
      </div>

      {error && <ErrorState message={error} />}

      {loading ? (
        <div className="poster-grid">
          {Array.from({ length: 12 }).map((_, index) => (
            <div key={index} className="aspect-[2/3] animate-pulse rounded-xl bg-ink-800" />
          ))}
        </div>
      ) : items.length === 0 ? (
        <EmptyState title="Hech narsa topilmadi" hint="Boshqa janr yoki filtrni sinab ko'ring" />
      ) : (
        <div className="poster-grid">
          {items.map((item) => (
            <MovieCardView key={item.id} item={item} kind={kind} wide />
          ))}
        </div>
      )}

      {pages > 1 && (
        <div className="flex items-center justify-center gap-3 pt-2">
          <button
            type="button"
            disabled={page <= 1}
            onClick={() => setPage((value) => Math.max(1, value - 1))}
            className="btn-secondary px-4 py-2 text-xs disabled:opacity-40"
          >
            ← Oldingi
          </button>
          <span className="text-xs text-white/50">
            {page} / {pages}
          </span>
          <button
            type="button"
            disabled={page >= pages}
            onClick={() => setPage((value) => Math.min(pages, value + 1))}
            className="btn-secondary px-4 py-2 text-xs disabled:opacity-40"
          >
            Keyingi →
          </button>
        </div>
      )}
    </div>
  );
}


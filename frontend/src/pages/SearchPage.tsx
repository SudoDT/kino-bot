import { useEffect, useMemo, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";

import { EmptyState, Spinner } from "../components/Feedback";
import MovieCardView from "../components/MovieCard";
import { api } from "../lib/api";
import type { Genre, MovieCard, Paginated, SeriesCard } from "../lib/types";

const SORTS = [
  { value: "newest", label: "Yangi" },
  { value: "views", label: "Ommabop" },
  { value: "rating", label: "Reyting" },
  { value: "title", label: "Alifbo" },
] as const;

export default function SearchPage() {
  const [params, setParams] = useSearchParams();
  const [query, setQuery] = useState(params.get("q") ?? "");
  const [kind, setKind] = useState<"movie" | "series">(
    (params.get("kind") as "movie" | "series") ?? "movie",
  );
  const [genre, setGenre] = useState(params.get("genre") ?? "");
  const [sort, setSort] = useState(params.get("sort") ?? "newest");
  const [year, setYear] = useState(params.get("year") ?? "");
  const [genres, setGenres] = useState<Genre[]>([]);
  const [results, setResults] = useState<(MovieCard | SeriesCard)[]>([]);
  const [loading, setLoading] = useState(false);
  const [touched, setTouched] = useState(false);
  const [showFilters, setShowFilters] = useState(false);
  const debounce = useRef<number | null>(null);

  const trimmed = useMemo(() => query.trim(), [query]);

  useEffect(() => {
    api.get<Genre[]>("/genres").then(setGenres).catch(() => undefined);
  }, []);

  useEffect(() => {
    const next = new URLSearchParams();
    if (trimmed) next.set("q", trimmed);
    if (kind !== "movie") next.set("kind", kind);
    if (genre) next.set("genre", genre);
    if (sort !== "newest") next.set("sort", sort);
    if (year) next.set("year", year);
    setParams(next, { replace: true });
  }, [trimmed, kind, genre, sort, year, setParams]);

  useEffect(() => {
    if (debounce.current) window.clearTimeout(debounce.current);

    const hasFilters = Boolean(genre || year || sort !== "newest");
    if (trimmed.length < 2 && !hasFilters) {
      setResults([]);
      setLoading(false);
      return;
    }

    setLoading(true);
    debounce.current = window.setTimeout(() => {
      api
        .get<Paginated<MovieCard | SeriesCard>>("/catalog/search", {
          q: trimmed || undefined,
          kind,
          genre: genre || undefined,
          year: year || undefined,
          sort,
          page: 1,
          page_size: 36,
        })
        .then((data) => {
          setResults(data.items);
          setTouched(true);
        })
        .catch(() => setResults([]))
        .finally(() => setLoading(false));
    }, 320);

    return () => {
      if (debounce.current) window.clearTimeout(debounce.current);
    };
  }, [trimmed, kind, genre, sort, year]);

  const resetFilters = () => {
    setGenre("");
    setYear("");
    setSort("newest");
  };

  const activeFilters = [genre, year, sort !== "newest" ? sort : ""].filter(Boolean).length;


  return (
    <div className="space-y-4 py-4">
      <div className="flex items-center justify-between gap-3">
        <h1 className="font-display text-xl font-extrabold tracking-tight">Qidiruv</h1>
        <button
          type="button"
          onClick={() => setShowFilters((v) => !v)}
          className={`flex items-center gap-1.5 rounded-full border px-3 py-1.5 text-[11px] font-medium transition ${
            activeFilters || showFilters
              ? "border-brand-500 bg-brand-500 text-ink-950"
              : "border-white/10 text-white/60 hover:border-white/25"
          }`}
        >
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2} className="h-3.5 w-3.5">
            <path d="M4 6h16M7 12h10M10 18h4" strokeLinecap="round" />
          </svg>
          Filtr{activeFilters ? ` ${activeFilters}` : ""}
        </button>
      </div>

      <div className="relative">
        <input
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          placeholder="Kino yoki serial nomi"
          className="input-field pl-10"
          autoComplete="off"
          inputMode="search"
        />
        <svg
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth={2}
          className="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-white/30"
        >
          <circle cx="11" cy="11" r="7" />
          <path d="M20 20l-4.5-4.5" strokeLinecap="round" />
        </svg>
        {query && (
          <button
            type="button"
            onClick={() => setQuery("")}
            className="absolute right-2.5 top-1/2 -translate-y-1/2 rounded-full p-1.5 text-xs text-white/40 transition hover:bg-white/10 hover:text-white"
            aria-label="Tozalash"
          >
            ✕
          </button>
        )}
      </div>

      <div className="flex gap-1.5">
        {(["movie", "series"] as const).map((value) => (
          <button
            key={value}
            type="button"
            onClick={() => setKind(value)}
            className={`chip flex-1 border text-center ${
              kind === value
                ? "border-brand-500 bg-brand-500 font-semibold text-ink-950"
                : "border-white/10 bg-white/[0.05] text-white/60"
            }`}
          >
            {value === "movie" ? "Kinolar" : "Seriallar"}
          </button>
        ))}
      </div>

      {showFilters && (
        <div className="card-surface space-y-3 p-3.5">
          <div>
            <p className="mb-1.5 text-[11px] font-semibold uppercase tracking-wider text-white/40">Janr</p>
            <div className="flex flex-wrap gap-1.5">
              <button
                type="button"
                onClick={() => setGenre("")}
                className={`chip border ${
                  !genre
                    ? "border-brand-500 bg-brand-500 text-ink-950"
                    : "border-white/10 bg-white/[0.05] text-white/60"
                }`}
              >
                Barchasi
              </button>
              {genres.map((g) => (
                <button
                  key={g.id}
                  type="button"
                  onClick={() => setGenre(g.slug)}
                  className={`chip border ${
                    genre === g.slug
                      ? "border-brand-500 bg-brand-500 text-ink-950"
                      : "border-white/10 bg-white/[0.05] text-white/60"
                  }`}
                >
                  {g.name_uz}
                </button>
              ))}
            </div>
          </div>

          <div className="flex gap-2">
            <div className="flex-1">
              <p className="mb-1.5 text-[11px] font-semibold uppercase tracking-wider text-white/40">Yil</p>
              <input
                value={year}
                onChange={(e) => setYear(e.target.value.replace(/\D/g, "").slice(0, 4))}
                placeholder="2024"
                inputMode="numeric"
                className="input-field py-2 text-xs"
              />
            </div>
            <div className="flex-1">
              <p className="mb-1.5 text-[11px] font-semibold uppercase tracking-wider text-white/40">Saralash</p>
              <select value={sort} onChange={(e) => setSort(e.target.value)} className="input-field py-2 text-xs">
                {SORTS.map((s) => (
                  <option key={s.value} value={s.value}>
                    {s.label}
                  </option>
                ))}
              </select>
            </div>
          </div>

          <button type="button" onClick={resetFilters} className="btn-ghost w-full justify-center text-xs">
            Filtrlarni tozalash
          </button>
        </div>
      )}

      {loading && <Spinner label="Qidirilmoqda..." />}

      {!loading && results.length > 0 && (
        <>
          <p className="text-[11px] text-white/40">{results.length} ta natija</p>
          <div className="poster-grid">
            {results.map((item) => (
              <MovieCardView key={`${kind}-${item.id}`} item={item} kind={kind} wide />
            ))}
          </div>
        </>
      )}

      {!loading && touched && results.length === 0 && (
        <EmptyState title="Hech narsa topilmadi" hint="Boshqa so'z yoki filtrni sinab ko'ring" />
      )}

      {!loading && !touched && trimmed.length < 2 && !activeFilters && (
        <EmptyState title="Qidirish uchun kamida 2 harf kiriting" icon="⌨️" />
      )}
    </div>
  );
}


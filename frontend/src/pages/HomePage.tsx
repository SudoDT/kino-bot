import { useEffect, useState } from "react";
import { Link } from "react-router-dom";

import { EmptyState, ErrorState, SkeletonRow } from "../components/Feedback";
import MovieCardView from "../components/MovieCard";
import { api, formatDuration, mediaUrl } from "../lib/api";
import type { HomeResponse } from "../lib/types";

export default function HomePage() {
  const [data, setData] = useState<HomeResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = () => {
    setError(null);
    api
      .get<HomeResponse>("/catalog/home")
      .then(setData)
      .catch((err: Error) => setError(err.message));
  };

  useEffect(load, []);

  if (error) {
    return (
      <div className="py-10">
        <ErrorState message={error} onRetry={load} />
      </div>
    );
  }

  if (!data) {
    return (
      <div className="space-y-6 py-6">
        <div className="h-52 animate-pulse rounded-2xl bg-ink-800" />
        <SkeletonRow />
        <SkeletonRow />
      </div>
    );
  }

  const hero = data.hero[0];

  return (
    <div className="space-y-8 py-4">
      {hero && <Hero item={hero} />}

      {data.continue_watching.length > 0 && (
        <Section title="Davom ettirish" subtitle="To'xtagan joyingizdan davom eting">
          <div className="flex gap-3 overflow-x-auto pb-1 no-scrollbar">
            {data.continue_watching.map((item) => (
              <Link
                key={`${item.kind}-${item.episode_id ?? item.movie_id}`}
                to={item.kind === "movie" ? `/movie/${item.movie_id}` : `/series/${item.series_id ?? ""}`}
                className="w-44 shrink-0 overflow-hidden rounded-xl bg-ink-800"
              >
                <div className="relative aspect-video">
                  {mediaUrl(item.poster_path) ? (
                    <img
                      src={mediaUrl(item.poster_path) as string}
                      alt={item.title}
                      className="h-full w-full object-cover"
                    />
                  ) : (
                    <div className="flex h-full items-center justify-center text-2xl text-white/20">▶</div>
                  )}
                  <div className="absolute inset-x-0 bottom-0 h-1 bg-white/20">
                    <div className="h-full bg-brand-500" style={{ width: `${item.progress}%` }} />
                  </div>
                </div>
                <p className="line-clamp-2 p-2 text-xs text-white/80">{item.title}</p>
              </Link>
            ))}
          </div>
        </Section>
      )}

      {data.sections.map((section) =>
        section.items.length ? (
          <Section
            key={section.key}
            title={section.title}
            action={{ to: "/movies", label: "Barchasi" }}
          >
            <div className="poster-rail rail-mask -mx-4 px-4">
              {section.items.map((movie) => (
                <MovieCardView key={movie.id} item={movie} />
              ))}
            </div>
          </Section>
        ) : null,
      )}

      {data.featured_series.length > 0 && (
        <Section title="Seriallar" action={{ to: "/series", label: "Barchasi" }}>
          <div className="poster-rail rail-mask -mx-4 px-4">
            {data.featured_series.map((series) => (
              <MovieCardView key={series.id} item={series} kind="series" />
            ))}
          </div>
        </Section>
      )}

      {data.genres.length > 0 && (
        <Section title="Janrlar">
          <div className="flex flex-wrap gap-1.5">
            {data.genres.map((genre) => (
              <Link
                key={genre.id}
                to={`/movies?genre=${genre.slug}`}
                className="chip border border-white/10 bg-white/[0.05] text-white/65 transition hover:border-brand-500/50 hover:bg-brand-500/10 hover:text-brand-300"
              >
                {genre.name_uz}
              </Link>
            ))}
          </div>
        </Section>
      )}

      {!hero && !data.sections.some((section) => section.items.length) && (
        <EmptyState title="Kontent hali qo'shilmagan" hint="Admin panel orqali kino qo'shing" />
      )}

      <Link
        to="/subscription"
        className="flex items-center gap-3 rounded-2xl border border-brand-500/25 bg-gradient-to-r from-brand-500/15 to-transparent p-4 transition hover:border-brand-500/50"
      >
        <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-brand-500 text-lg text-ink-950">
          ⚡
        </span>
        <div className="min-w-0 flex-1">
          <p className="text-sm font-semibold text-white">Tarifni yangilang</p>
          <p className="text-[11px] text-white/50">1080p, reklamasiz, 10 qurilma</p>
        </div>
        <span className="text-brand-400">→</span>
      </Link>
    </div>
  );
}


function Hero({ item }: { item: HomeResponse["hero"][number] }) {
  const image = mediaUrl(item.backdrop_path || item.poster_path);
  return (
    <section className="relative -mx-4 overflow-hidden">
      <div className="relative aspect-[16/11] w-full sm:aspect-[21/9]">
        {image ? (
          <img src={image} alt={item.title} className="h-full w-full object-cover" />
        ) : (
          <div className="flex h-full w-full items-center justify-center bg-ink-800 text-5xl">🎬</div>
        )}
        <div className="absolute inset-0 bg-hero-side" />
        <div className="absolute inset-0 bg-hero-fade" />

        <div className="absolute inset-x-0 bottom-0 p-4 sm:p-8">
          <span className="mb-2 inline-flex items-center gap-1.5 rounded-full bg-brand-500 px-2.5 py-1 text-[10px] font-extrabold uppercase tracking-wider text-ink-950">
            ● Premyera
          </span>
          <h1 className="max-w-2xl font-display text-2xl font-extrabold leading-tight text-white drop-shadow-lg sm:text-4xl">
            {item.title}
          </h1>
          <p className="mt-2 flex flex-wrap items-center gap-x-2.5 gap-y-1 text-xs text-white/60">
            {item.release_year && <span>{item.release_year}</span>}
            {item.imdb_rating ? (
              <span className="font-semibold text-gold">★ {item.imdb_rating}</span>
            ) : null}
            {item.duration_seconds ? <span>· {formatDuration(item.duration_seconds)}</span> : null}
            {item.country && <span>· {item.country}</span>}
            {item.age_rating && (
              <span className="rounded border border-white/25 px-1 text-[10px]">{item.age_rating}</span>
            )}
          </p>

          <div className="mt-4 flex flex-wrap gap-2">
            <Link
              to={`/movie/${item.slug}`}
              className="btn-primary px-5 py-2.5 text-sm"
            >
              ▶ Tomosha qilish
            </Link>
            <Link to="/movies" className="btn-secondary px-4 py-2.5 text-sm">
              Barcha kinolar
            </Link>
          </div>
        </div>
      </div>
    </section>
  );
}


function Section({
  title,
  subtitle,
  action,
  children,
}: {
  title: string;
  subtitle?: string;
  action?: { to: string; label: string };
  children: React.ReactNode;
}) {
  return (
    <section>
      <div className="mb-3 flex items-end justify-between gap-3">
        <div className="min-w-0">
          <h2 className="section-title flex items-center gap-2">
            <span className="h-4 w-1 rounded-full bg-brand-500" />
            {title}
          </h2>
          {subtitle && <p className="mt-0.5 pl-3 text-[11px] text-white/35">{subtitle}</p>}
        </div>
        {action && (
          <Link
            to={action.to}
            className="shrink-0 rounded-full border border-white/10 px-2.5 py-1 text-[11px] font-medium text-white/55 transition hover:border-brand-500/50 hover:text-brand-400"
          >
            {action.label}
          </Link>
        )}
      </div>
      {children}
    </section>
  );
}



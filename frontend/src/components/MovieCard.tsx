import { Link } from "react-router-dom";

import { formatDuration, mediaUrl } from "../lib/api";
import type { MovieCard, SeriesCard } from "../lib/types";

const ACCESS_STYLE: Record<string, string> = {
  free: "bg-accent-500 text-ink-950",
  basic: "bg-sky-400 text-ink-950",
  pro: "bg-brand-500 text-ink-950",
};

const ACCESS_LABEL: Record<string, string> = { free: "BEPUL", basic: "BASIC", pro: "PRO" };

interface Props {
  item: MovieCard | SeriesCard;
  kind?: "movie" | "series";
  wide?: boolean;
}

export default function MovieCardView({ item, kind = "movie", wide = false }: Props) {
  const poster = mediaUrl(item.poster_path);
  const href = kind === "series" ? `/series/${item.slug}` : `/movie/${item.slug}`;
  const duration = "duration_seconds" in item ? formatDuration(item.duration_seconds) : "";
  const episodes = "episodes_count" in item ? item.episodes_count : undefined;

  return (
    <Link
      to={href}
      className={`group relative block shrink-0 overflow-hidden rounded-xl bg-ink-800 transition duration-300 hover:z-10 hover:-translate-y-1 ${
        wide ? "w-full" : "w-[136px] sm:w-[150px]"
      }`}
      aria-label={item.title}
    >
      <div className="relative aspect-[2/3] w-full overflow-hidden">
        {poster ? (
          <img
            src={poster}
            alt={item.title}
            loading="lazy"
            className="h-full w-full object-cover transition duration-500 group-hover:scale-[1.06]"
          />
        ) : (
          <div className="flex h-full w-full items-center justify-center bg-ink-750 text-3xl text-white/15">
            🎬
          </div>
        )}

        {/* bottom scrim so the title is readable over bright posters */}
        <div className="absolute inset-x-0 bottom-0 h-16 bg-gradient-to-t from-ink-950/95 to-transparent" />

        <div className="absolute inset-x-0 top-0 flex items-start justify-between gap-1 p-1.5">
          <span
            className={`rounded px-1.5 py-0.5 text-[9px] font-extrabold uppercase tracking-wider ${
              ACCESS_STYLE[item.access_level] ?? "bg-white/85 text-ink-950"
            }`}
          >
            {ACCESS_LABEL[item.access_level] ?? item.access_level}
          </span>
          {item.locked && (
            <span className="rounded bg-ink-950/85 px-1.5 py-0.5 text-[9px] backdrop-blur">🔒</span>
          )}
        </div>

        {typeof item.imdb_rating === "number" && item.imdb_rating > 0 && (
          <span className="absolute bottom-1.5 left-1.5 rounded bg-ink-950/85 px-1.5 py-0.5 text-[10px] font-bold text-gold backdrop-blur">
            ★ {item.imdb_rating.toFixed(1)}
          </span>
        )}

        <div className="absolute inset-0 flex items-center justify-center bg-ink-950/45 opacity-0 transition group-hover:opacity-100">
          <span className="flex h-10 w-10 items-center justify-center rounded-full bg-brand-500 text-sm text-ink-950 shadow-glow">
            ▶
          </span>
        </div>
      </div>

      <div className="absolute inset-x-0 bottom-0 p-2">
        <h3 className="line-clamp-2 text-[12px] font-semibold leading-snug text-white drop-shadow">
          {item.title}
        </h3>
        <p className="mt-0.5 flex items-center gap-1 text-[10px] text-white/50">
          {item.release_year && <span>{item.release_year}</span>}
          {duration && <span>· {duration}</span>}
          {episodes ? <span>· {episodes} qism</span> : null}
        </p>
      </div>
    </Link>
  );
}


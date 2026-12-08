import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";

import { ErrorState, Spinner } from "../components/Feedback";
import VideoPlayer from "../components/VideoPlayer";
import { api, formatDuration, mediaUrl } from "../lib/api";
import { haptic } from "../lib/telegram";
import type { MovieDetail } from "../lib/types";

export default function MoviePage() {
  const { slug } = useParams<{ slug: string }>();
  const [movie, setMovie] = useState<MovieDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [playing, setPlaying] = useState(false);
  const [favoriteBusy, setFavoriteBusy] = useState(false);

  useEffect(() => {
    if (!slug) return;
    setError(null);
    api
      .get<MovieDetail>(`/catalog/movies/${slug}`)
      .then(setMovie)
      .catch((err: Error) => setError(err.message));
  }, [slug]);

  const toggleFavorite = async () => {
    if (!movie) return;
    setFavoriteBusy(true);
    try {
      await api.post(`/favorites/toggle?movie_id=${movie.id}`);
      setMovie({ ...movie, is_favorite: !movie.is_favorite });
      haptic("success");
    } catch {
      haptic("error");
    } finally {
      setFavoriteBusy(false);
    }
  };

  if (error) {
    return (
      <div className="py-10">
        <ErrorState message={error} />
      </div>
    );
  }

  if (!movie) {
    return (
      <div className="py-10">
        <Spinner label="Kino yuklanmoqda..." />
      </div>
    );
  }

  const poster = mediaUrl(movie.backdrop_path || movie.poster_path);
  const hasVideo = (movie.video_files?.length ?? 0) > 0;

  return (
    <div className="space-y-5 py-4">
      <Link to="/movies" className="inline-flex items-center gap-1 text-xs text-white/50 hover:text-white">
        ← Kinolar
      </Link>

      {playing && hasVideo ? (
        <VideoPlayer
          movieId={movie.id}
          title={movie.title}
          posterPath={movie.poster_path}
          startPosition={movie.watch_progress}
        />
      ) : (
        <button
          type="button"
          onClick={() => hasVideo && setPlaying(true)}
          className="group relative block w-full overflow-hidden rounded-xl"
        >
          {poster ? (
            <img src={poster} alt={movie.title} className="aspect-video w-full object-cover" />
          ) : (
            <div className="flex aspect-video w-full items-center justify-center bg-ink-800 text-4xl">🎬</div>
          )}
          <span className="absolute inset-0 flex flex-col items-center justify-center gap-2 bg-black/45 transition group-hover:bg-black/30">
            <span className="flex h-16 w-16 items-center justify-center rounded-full bg-brand-600 text-2xl shadow-glow">
              ▶
            </span>
            {!hasVideo && <span className="text-xs text-white/60">Video hali yuklanmagan</span>}
          </span>
        </button>
      )}

      <MovieInfo movie={movie} onToggleFavorite={toggleFavorite} favoriteBusy={favoriteBusy} />
    </div>
  );
}

function MovieInfo({
  movie,
  onToggleFavorite,
  favoriteBusy,
}: {
  movie: MovieDetail;
  onToggleFavorite: () => Promise<void>;
  favoriteBusy: boolean;
}) {
  return (
    <section className="space-y-3">
      <div className="flex items-start justify-between gap-3">
        <div>
          <h1 className="font-display text-xl font-bold leading-tight">{movie.title}</h1>
          <p className="mt-1 flex flex-wrap items-center gap-2 text-xs text-white/50">
            {movie.release_year && <span>{movie.release_year}</span>}
            {movie.country && <span>· {movie.country}</span>}
            {movie.age_rating && <span>· {movie.age_rating}</span>}
            {movie.duration_seconds ? <span>· {formatDuration(movie.duration_seconds)}</span> : null}
            {movie.imdb_rating ? <span className="text-gold">· ★ {movie.imdb_rating}</span> : null}
          </p>
        </div>
        <button
          type="button"
          onClick={() => void onToggleFavorite()}
          disabled={favoriteBusy}
          className={`shrink-0 rounded-xl border px-3 py-2 text-lg transition ${
            movie.is_favorite
              ? "border-brand-500 bg-brand-600/20 text-brand-300"
              : "border-white/10 bg-white/5 text-white/60"
          }`}
          aria-label="Sevimlilarga qo'shish"
        >
          {movie.is_favorite ? "♥" : "♡"}
        </button>
      </div>

      {movie.locked && (
        <div className="rounded-xl border border-gold/30 bg-gold/10 p-3 text-sm text-gold">
          {movie.access_denied_reason || "Bu kontent uchun tarif kerak"}{" "}
          <Link to="/subscription" className="underline">
            Tarifni ko'rish
          </Link>
        </div>
      )}

      {movie.genres && movie.genres.length > 0 && (
        <div className="flex flex-wrap gap-2">
          {movie.genres.map((genre) => (
            <span key={genre.id} className="chip bg-white/5 text-white/60">
              {genre.name_uz}
            </span>
          ))}
        </div>
      )}

      {movie.description && <p className="text-sm leading-relaxed text-white/70">{movie.description}</p>}

      {movie.cast && movie.cast.length > 0 && (
        <div>
          <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-white/40">Rollarda</h3>
          <div className="flex gap-2 overflow-x-auto pb-1 no-scrollbar">
            {movie.cast.map((person) => (
              <div key={person.id} className="w-24 shrink-0 rounded-lg bg-ink-800 p-2 text-center">
                <p className="line-clamp-2 text-[10px] text-white/70">{person.full_name}</p>
              </div>
            ))}
          </div>
        </div>
      )}
    </section>
  );
}

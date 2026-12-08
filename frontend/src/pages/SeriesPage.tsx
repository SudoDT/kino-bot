import { useEffect, useMemo, useState } from "react";
import { Link, useParams } from "react-router-dom";

import { ErrorState, Spinner } from "../components/Feedback";
import VideoPlayer from "../components/VideoPlayer";
import { api, formatDuration, mediaUrl } from "../lib/api";
import { haptic } from "../lib/telegram";
import type { EpisodeOut, SeasonOut, SeriesDetail } from "../lib/types";

export default function SeriesPage() {
  const { slug } = useParams<{ slug: string }>();
  const [series, setSeries] = useState<SeriesDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [seasonNumber, setSeasonNumber] = useState(1);
  const [episode, setEpisode] = useState<EpisodeOut | null>(null);

  useEffect(() => {
    if (!slug) return;
    setError(null);
    api
      .get<SeriesDetail>(`/catalog/series/${slug}`)
      .then((data) => {
        setSeries(data);
        const firstSeason = data.seasons[0];
        setSeasonNumber(firstSeason?.season_number ?? 1);
        setEpisode(firstSeason?.episodes[0] ?? null);
      })
      .catch((err: Error) => setError(err.message));
  }, [slug]);

  const season: SeasonOut | undefined = useMemo(
    () => series?.seasons.find((item) => item.season_number === seasonNumber),
    [series, seasonNumber],
  );

  const episodeIndex =
    season && episode ? season.episodes.findIndex((item) => item.id === episode.id) : -1;
  const nextEpisode = season && episodeIndex >= 0 ? season.episodes[episodeIndex + 1] : undefined;

  const toggleFavorite = async () => {
    if (!series) return;
    try {
      await api.post(`/favorites/toggle?series_id=${series.id}`);
      setSeries({ ...series, is_favorite: !series.is_favorite });
      haptic("success");
    } catch {
      haptic("error");
    }
  };

  if (error) {
    return (
      <div className="py-10">
        <ErrorState message={error} />
      </div>
    );
  }

  if (!series) {
    return (
      <div className="py-10">
        <Spinner label="Serial yuklanmoqda..." />
      </div>
    );
  }

  const hasVideo = (episode?.video_files?.length ?? 0) > 0;

  return (
    <div className="space-y-5 py-4">
      <Link to="/series" className="inline-flex items-center gap-1 text-xs text-white/50 hover:text-white">
        ← Seriallar
      </Link>

      {episode && hasVideo ? (
        <VideoPlayer
          episodeId={episode.id}
          seriesId={series.id}
          title={`${series.title} · ${episode.episode_number}-qism`}
          posterPath={episode.poster_path ?? series.poster_path}
          startPosition={episode.watch_progress}
          hasNextEpisode={Boolean(nextEpisode)}
          onNextEpisode={() => nextEpisode && setEpisode(nextEpisode)}
        />
      ) : (
        <div className="relative overflow-hidden rounded-xl bg-ink-850">
          {mediaUrl(series.backdrop_path || series.poster_path) && (
            <img
              src={mediaUrl(series.backdrop_path || series.poster_path) as string}
              alt={series.title}
              className="aspect-video w-full object-cover opacity-40"
            />
          )}
          <div className="absolute inset-0 flex flex-col items-center justify-center gap-1 bg-black/50 text-center">
            <span className="text-3xl">🕓</span>
            <p className="text-sm text-white/70">Qism videosi hali yuklanmagan</p>
          </div>
        </div>
      )}

      <SeriesInfo
        series={series}
        season={season}
        activeEpisodeId={episode?.id ?? null}
        seasonNumber={seasonNumber}
        onSeasonChange={setSeasonNumber}
        onEpisodeSelect={setEpisode}
        onToggleFavorite={toggleFavorite}
      />
    </div>
  );
}

function SeriesInfo({
  series,
  season,
  seasonNumber,
  activeEpisodeId,
  onSeasonChange,
  onEpisodeSelect,
  onToggleFavorite,
}: {
  series: SeriesDetail;
  season?: SeasonOut;
  seasonNumber: number;
  activeEpisodeId: number | null;
  onSeasonChange: (value: number) => void;
  onEpisodeSelect: (episode: EpisodeOut) => void;
  onToggleFavorite: () => Promise<void>;
}) {
  return (
    <section className="space-y-3">
      <div className="flex items-start justify-between gap-3">
        <div>
          <h1 className="font-display text-xl font-bold leading-tight">{series.title}</h1>
          <p className="mt-1 flex flex-wrap items-center gap-2 text-xs text-white/50">
            {series.release_year && <span>{series.release_year}</span>}
            {series.country && <span>· {series.country}</span>}
            {series.age_rating && <span>· {series.age_rating}</span>}
            <span>· {series.seasons_count} mavsum</span>
            <span>· {series.episodes_count} qism</span>
          </p>
        </div>
        <button
          type="button"
          onClick={() => void onToggleFavorite()}
          className={`shrink-0 rounded-xl border px-3 py-2 text-lg transition ${
            series.is_favorite
              ? "border-brand-500 bg-brand-600/20 text-brand-300"
              : "border-white/10 bg-white/5 text-white/60"
          }`}
          aria-label="Sevimlilar"
        >
          {series.is_favorite ? "♥" : "♡"}
        </button>
      </div>

      {series.locked && (
        <div className="rounded-xl border border-gold/30 bg-gold/10 p-3 text-sm text-gold">
          {series.access_denied_reason || "Bu serial uchun tarif kerak"}{" "}
          <Link to="/subscription" className="underline">
            Tarifni ko'rish
          </Link>
        </div>
      )}

      {series.description && <p className="text-sm leading-relaxed text-white/70">{series.description}</p>}

      {series.seasons.length > 1 && (
        <div className="flex gap-2 overflow-x-auto pb-1 no-scrollbar">
          {series.seasons.map((item) => (
            <button
              key={item.id}
              type="button"
              onClick={() => onSeasonChange(item.season_number)}
              className={`chip shrink-0 border ${
                item.season_number === seasonNumber
                  ? "border-brand-500 bg-brand-600/20 text-brand-300"
                  : "border-white/10 bg-white/5 text-white/60"
              }`}
            >
              {item.title || `${item.season_number}-mavsum`}
            </button>
          ))}
        </div>
      )}

      <div className="space-y-2">
        {season?.episodes.map((item) => (
          <button
            key={item.id}
            type="button"
            onClick={() => onEpisodeSelect(item)}
            className={`flex w-full items-center gap-3 rounded-xl border p-2.5 text-left transition ${
              activeEpisodeId === item.id
                ? "border-brand-500/60 bg-brand-600/10"
                : "border-white/10 bg-ink-850 hover:bg-ink-800"
            }`}
          >
            <div className="relative h-14 w-24 shrink-0 overflow-hidden rounded-lg bg-ink-700">
              {mediaUrl(item.poster_path ?? series.poster_path) ? (
                <img
                  src={mediaUrl(item.poster_path ?? series.poster_path) as string}
                  alt={item.title ?? ""}
                  className="h-full w-full object-cover"
                />
              ) : (
                <span className="flex h-full items-center justify-center text-xs text-white/30">▶</span>
              )}
              {Boolean(item.watch_progress) && (
                <span className="absolute inset-x-0 bottom-0 h-0.5 bg-brand-500" />
              )}
            </div>
            <div className="min-w-0 flex-1">
              <p className="truncate text-sm font-medium">
                {item.episode_number}-qism{item.title ? ` · ${item.title}` : ""}
              </p>
              <p className="mt-0.5 text-[11px] text-white/40">
                {formatDuration(item.duration_seconds)}
                {(item.video_files?.length ?? 0) === 0 ? " · yuklanmagan" : ""}
              </p>
            </div>
            {activeEpisodeId === item.id && <span className="text-xs text-brand-400">●</span>}
          </button>
        ))}
        {(!season || season.episodes.length === 0) && (
          <p className="py-6 text-center text-sm text-white/40">Bu mavsumda qismlar yo'q</p>
        )}
      </div>
    </section>
  );
}


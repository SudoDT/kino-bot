/**
 * HLS player with signed stream tokens, plan-based quality, pre-roll ads and
 * resume-from-position progress reporting.
 */
import Hls from "hls.js";
import { useCallback, useEffect, useRef, useState } from "react";

import { apiRequest, mediaUrl } from "../lib/api";
import { haptic, openLink } from "../lib/telegram";
import type { StreamToken } from "../lib/types";

interface Props {
  movieId?: number;
  episodeId?: number;
  seriesId?: number;
  title: string;
  posterPath?: string | null;
  startPosition?: number | null;
  autoPlay?: boolean;
  onNextEpisode?: () => void;
  hasNextEpisode?: boolean;
}

interface ProgressPayload {
  position_seconds: number;
  duration_seconds: number | null;
  quality: string | null;
}

export default function VideoPlayer({
  movieId,
  episodeId,
  seriesId,
  title,
  posterPath,
  startPosition,
  autoPlay = true,
  onNextEpisode,
  hasNextEpisode,
}: Props) {
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const hlsRef = useRef<Hls | null>(null);
  const lastReport = useRef(0);

  const [stream, setStream] = useState<StreamToken | null>(null);
  const [quality, setQuality] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [adSecondsLeft, setAdSecondsLeft] = useState(0);
  const [adFinished, setAdFinished] = useState(true);

  const ad = stream?.ad ?? null;

  const loadStream = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const path = movieId ? `/movies/${movieId}/stream` : `/episodes/${episodeId}/stream`;
      const data = await apiRequest<StreamToken>(path, { method: "POST" });
      setStream(data);
      setQuality(data.qualities[data.qualities.length - 1] ?? null);
      if (data.ad) {
        setAdSecondsLeft(data.ad.duration_seconds);
        setAdFinished(false);
      } else {
        setAdFinished(true);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Videoni yuklashda xatolik");
    } finally {
      setLoading(false);
    }
  }, [movieId, episodeId]);

  useEffect(() => {
    void loadStream();
  }, [loadStream]);

  // Advertisement countdown
  useEffect(() => {
    if (adFinished) return;
    if (adSecondsLeft <= 0) {
      setAdFinished(true);
      haptic("success");
      return;
    }
    const timer = window.setTimeout(() => setAdSecondsLeft((value) => value - 1), 1000);
    return () => window.clearTimeout(timer);
  }, [adSecondsLeft, adFinished]);

  // Attach the HLS source once the token is available and the ad is done
  useEffect(() => {
    const video = videoRef.current;
    if (!video || !stream || !adFinished || !quality) return;

    const masterPath = mediaUrl(
      movieId ? `hls/movies/${movieId}/master.m3u8` : `hls/episodes/${episodeId}/master.m3u8`,
    );
    if (!masterPath) return;

    const source = `${masterPath}?token=${encodeURIComponent(stream.token)}`;
    const resumeAt = startPosition && startPosition > 5 ? startPosition : 0;

    const start = () => {
      if (resumeAt) video.currentTime = resumeAt;
      if (autoPlay) void video.play().catch(() => undefined);
    };

    if (video.canPlayType("application/vnd.apple.mpegurl")) {
      video.src = source;
      video.addEventListener("loadedmetadata", start, { once: true });
      return () => video.removeEventListener("loadedmetadata", start);
    }

    if (Hls.isSupported()) {
      const hls = new Hls({ capLevelToPlayerSize: true, maxBufferLength: 30 });
      hlsRef.current = hls;
      hls.loadSource(source);
      hls.attachMedia(video);
      hls.on(Hls.Events.MANIFEST_PARSED, start);
      hls.on(Hls.Events.ERROR, (_event, data) => {
        if (data.fatal) setError("Video oqimini yuklab bo'lmadi. Qayta urinib ko'ring.");
      });
      return () => {
        hls.destroy();
        hlsRef.current = null;
      };
    }

    setError("Brauzeringiz HLS formatini qo'llab-quvvatlamaydi");
    return undefined;
  }, [stream, adFinished, quality, movieId, episodeId, startPosition, autoPlay]);

  // Progress reporting: persisted every 15s and on completion.
  useEffect(() => {
    const video = videoRef.current;
    if (!video) return;

    const buildUrl = () => {
      const query = new URLSearchParams();
      if (movieId) query.set("movie_id", String(movieId));
      if (episodeId) query.set("episode_id", String(episodeId));
      if (seriesId) query.set("series_id", String(seriesId));
      return `/progress?${query.toString()}`;
    };

    const send = (position: number, duration: number) => {
      const payload: ProgressPayload = {
        position_seconds: Math.floor(position),
        duration_seconds: Number.isFinite(duration) ? Math.floor(duration) : null,
        quality,
      };
      void apiRequest(buildUrl(), { method: "POST", body: payload }).catch(() => undefined);
    };

    const onTimeUpdate = () => {
      const now = Date.now();
      if (now - lastReport.current < 15000) return;
      lastReport.current = now;
      send(video.currentTime, video.duration);
    };

    const onEnded = () => {
      send(video.duration, video.duration);
      if (hasNextEpisode && onNextEpisode) onNextEpisode();
    };

    video.addEventListener("timeupdate", onTimeUpdate);
    video.addEventListener("ended", onEnded);
    return () => {
      video.removeEventListener("timeupdate", onTimeUpdate);
      video.removeEventListener("ended", onEnded);
      if (video.duration && video.currentTime > 5) send(video.currentTime, video.duration);
    };
  }, [movieId, episodeId, seriesId, quality, hasNextEpisode, onNextEpisode]);

  const switchQuality = (next: string) => {
    const video = videoRef.current;
    const position = video?.currentTime ?? 0;
    setQuality(next);
    if (!video || !stream) return;

    const path = mediaUrl(
      movieId ? `hls/movies/${movieId}/${next}/index.m3u8` : `hls/episodes/${episodeId}/${next}/index.m3u8`,
    );
    if (!path) return;
    video.src = `${path}?token=${encodeURIComponent(stream.token)}`;
    video.currentTime = position;
    if (autoPlay) void video.play().catch(() => undefined);
  };

  if (error) {
    return (
      <div className="flex aspect-video w-full flex-col items-center justify-center gap-3 rounded-xl bg-ink-850 p-6 text-center">
        <span className="text-3xl">⚠️</span>
        <p className="text-sm text-white/70">{error}</p>
        <button
          type="button"
          onClick={() => void loadStream()}
          className="rounded-lg bg-white/10 px-4 py-2 text-sm transition hover:bg-white/15"
        >
          Qayta urinish
        </button>
      </div>
    );
  }

  return (
    <div className="space-y-3">
      <div className="relative overflow-hidden rounded-xl bg-black">
        {loading && (
          <div className="absolute inset-0 z-20 flex items-center justify-center bg-black/80">
            <span className="h-10 w-10 animate-spin rounded-full border-2 border-white/20 border-t-brand-500" />
          </div>
        )}

        {!adFinished && ad && (
          <div className="absolute inset-0 z-30 flex flex-col items-center justify-center gap-4 bg-ink-950/95 p-6 text-center">
            <span className="rounded-full bg-white/10 px-3 py-1 text-[11px] uppercase tracking-wider text-white/60">
              Reklama · {adSecondsLeft}s
            </span>

            {ad.type === "video" && ad.media_url ? (
              <video src={ad.media_url} autoPlay muted playsInline className="max-h-64 rounded-lg" />
            ) : ad.type === "image" && ad.media_url ? (
              <img src={ad.media_url} alt={ad.title} className="max-h-56 rounded-lg object-contain" />
            ) : (
              <p className="max-w-sm text-lg font-semibold">{ad.text || ad.title}</p>
            )}

            {ad.destination_url && (
              <button
                type="button"
                onClick={() => openLink(ad.destination_url as string)}
                className="rounded-lg bg-brand-600 px-4 py-2 text-sm font-semibold transition hover:bg-brand-500"
              >
                {ad.button_label || "Postni ko'rish"}
              </button>
            )}
            <p className="text-xs text-white/40">Reklama tugagach video avtomatik boshlanadi</p>
          </div>
        )}

        <video
          ref={videoRef}
          controls
          playsInline
          poster={mediaUrl(posterPath) ?? undefined}
          className="aspect-video w-full bg-black"
          controlsList="nodownload"
        />
      </div>

      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="text-sm font-medium text-white/70">{title}</h2>
        {stream && stream.qualities.length > 1 && (
          <div className="flex items-center gap-1 rounded-lg bg-ink-800 p-1">
            {stream.qualities.map((item) => (
              <button
                key={item}
                type="button"
                onClick={() => switchQuality(item)}
                className={`rounded-md px-2.5 py-1 text-xs font-medium transition ${
                  quality === item ? "bg-brand-600 text-white" : "text-white/60 hover:text-white"
                }`}
              >
                {item}
              </button>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}


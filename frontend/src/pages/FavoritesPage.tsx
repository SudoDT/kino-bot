import { useEffect, useState } from "react";

import { EmptyState, ErrorState, Spinner } from "../components/Feedback";
import MovieCardView from "../components/MovieCard";
import { api } from "../lib/api";
import type { MovieCard, SeriesCard } from "../lib/types";

interface FavoritesResponse {
  movies: MovieCard[];
  series: SeriesCard[];
  total: number;
}

export default function FavoritesPage() {
  const [data, setData] = useState<FavoritesResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api
      .get<FavoritesResponse>("/favorites")
      .then(setData)
      .catch((err: Error) => setError(err.message));
  }, []);

  if (error) return <div className="py-10"><ErrorState message={error} /></div>;
  if (!data) return <div className="py-10"><Spinner label="Yuklanmoqda..." /></div>;

  return (
    <div className="space-y-5 py-4">
      <h1 className="font-display text-xl font-bold">Sevimlilar</h1>

      {data.total === 0 && (
        <EmptyState title="Sevimlilar bo'sh" hint="Kino kartochkasidagi ♡ tugmasini bosing" icon="♥" />
      )}

      {data.movies.length > 0 && (
        <div>
          <h2 className="mb-2 text-xs font-semibold uppercase tracking-wide text-white/40">Kinolar</h2>
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-5">
            {data.movies.map((movie) => (
              <MovieCardView key={movie.id} item={movie} />
            ))}
          </div>
        </div>
      )}

      {data.series.length > 0 && (
        <div>
          <h2 className="mb-2 text-xs font-semibold uppercase tracking-wide text-white/40">Seriallar</h2>
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-5">
            {data.series.map((series) => (
              <MovieCardView key={series.id} item={series} kind="series" />
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

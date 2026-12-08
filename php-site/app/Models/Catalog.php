<?php

declare(strict_types=1);

namespace KinoBot\Models;

use KinoBot\Core\Db;

/**
 * Catalogue access layer.
 *
 * Uses MySQL when configured (table names mirror the Python backend). Otherwise it
 * falls back to a built-in demo catalogue so every page and filter still works.
 */
final class Catalog
{
    /** @return array<int, array<string, mixed>> */
    public static function movies(string $q = '', string $genre = '', int $page = 1, int $perPage = 24): array
    {
        if (Db::isReady()) {
            $sql = "SELECT m.id, m.slug, m.title, m.title_ru, m.poster_path, m.release_year,
                           m.access_level, m.duration_seconds, m.imdb_rating, m.views_count
                      FROM movies m
                     WHERE m.status = 'published'";
            $params = [];
            if ($q !== '') {
                $sql .= " AND (LOWER(m.title) LIKE :q OR LOWER(COALESCE(m.title_ru, '')) LIKE :q)";
                $params[':q'] = '%' . mb_strtolower($q) . '%';
            }
            $sql .= ' ORDER BY m.created_at DESC LIMIT :limit OFFSET :offset';
            $params[':limit'] = $perPage;
            $params[':offset'] = max(0, ($page - 1) * $perPage);
            $rows = Db::all($sql, $params);
            if ($rows !== []) {
                return array_map([self::class, 'normalise'], $rows);
            }
        }

        return self::demoMovies($q, $genre, $page, $perPage);
    }

    /** @return array<int, array<string, mixed>> */
    public static function series(string $q = '', int $page = 1, int $perPage = 24): array
    {
        if (Db::isReady()) {
            $sql = "SELECT s.id, s.slug, s.title, s.title_ru, s.poster_path, s.release_year,
                           s.access_level, s.views_count
                      FROM series s WHERE s.status = 'published'";
            $params = [];
            if ($q !== '') {
                $sql .= " AND (LOWER(s.title) LIKE :q OR LOWER(COALESCE(s.title_ru, '')) LIKE :q)";
                $params[':q'] = '%' . mb_strtolower($q) . '%';
            }
            $sql .= ' ORDER BY s.created_at DESC LIMIT :limit OFFSET :offset';
            $params[':limit'] = $perPage;
            $params[':offset'] = max(0, ($page - 1) * $perPage);
            $rows = Db::all($sql, $params);
            if ($rows !== []) {
                return array_map([self::class, 'normalise'], $rows);
            }
        }

        return self::demoSeries($q, $page, $perPage);
    }

    public static function movieBySlug(string $slug): ?array
    {
        if (Db::isReady()) {
            $row = Db::first('SELECT * FROM movies WHERE slug = :slug LIMIT 1', [':slug' => $slug]);
            if ($row !== null) {
                return self::normalise($row);
            }
        }
        foreach (self::demoMovies('', '', 1, 100) as $movie) {
            if ($movie['slug'] === $slug) {
                return $movie;
            }
        }
        return null;
    }

    public static function seriesBySlug(string $slug): ?array
    {
        if (Db::isReady()) {
            $row = Db::first('SELECT * FROM series WHERE slug = :slug LIMIT 1', [':slug' => $slug]);
            if ($row !== null) {
                return self::normalise($row);
            }
        }
        foreach (self::demoSeries('', 1, 100) as $show) {
            if ($show['slug'] === $slug) {
                return $show;
            }
        }
        return null;
    }

    /** @return array<string, string> slug => label */
    public static function genres(): array
    {
        if (Db::isReady()) {
            $rows = Db::all('SELECT slug, name_uz FROM genres WHERE is_active = 1 ORDER BY name_uz');
            if ($rows !== []) {
                return array_column($rows, 'name_uz', 'slug');
            }
        }
        return [
            'action' => 'Jangari',
            'drama' => 'Drama',
            'comedy' => 'Komediya',
            'fantasy' => 'Fantastika',
            'thriller' => 'Triller',
            'animation' => 'Multfilm',
        ];
    }

    public static function stats(): array
    {
        if (Db::isReady()) {
            return [
                'movies' => Db::scalar("SELECT COUNT(*) FROM movies WHERE status = 'published'"),
                'series' => Db::scalar("SELECT COUNT(*) FROM series WHERE status = 'published'"),
                'genres' => Db::scalar('SELECT COUNT(*) FROM genres WHERE is_active = 1'),
            ];
        }
        return [
            'movies' => count(self::demoMovies('', '', 1, 100)),
            'series' => count(self::demoSeries('', 1, 100)),
            'genres' => count(self::genres()),
        ];
    }

    /** Fill the fields the views use, whatever the source. */
    private static function normalise(array $row): array
    {
        $row['title'] = (string) ($row['title'] ?? 'Nomsiz');
        $row['slug'] = (string) ($row['slug'] ?? '');
        $row['access_level'] = (string) ($row['access_level'] ?? 'free');
        $row['release_year'] = isset($row['release_year']) ? (int) $row['release_year'] : null;
        $row['imdb_rating'] = isset($row['imdb_rating']) ? (float) $row['imdb_rating'] : null;
        $row['views_count'] = (int) ($row['views_count'] ?? 0);
        $row['duration_seconds'] = isset($row['duration_seconds']) ? (int) $row['duration_seconds'] : null;
        return $row;
    }

    /** @return array<int, array<string, mixed>> */
    private static function demoMovies(string $q, string $genre, int $page, int $perPage): array
    {
        $all = [
            ['id' => 1, 'slug' => 'oqshom-yomgiri', 'title' => "Oqshom yomg'iri", 'title_ru' => 'Vecherniy dozhd',
             'poster_path' => null, 'release_year' => 2025, 'access_level' => 'free',
             'duration_seconds' => 6420, 'imdb_rating' => 7.9, 'views_count' => 18420,
             'genre' => 'Drama', 'genre_slug' => 'drama',
             'description' => "Yomg'irli oqshomda tasodifan uchrashgan ikki notanish inson —" .
                 " shahar shovqinidan qochib, bir kechada o'z hayotlarining eng muhim savollariga javob izlaydi." .
                 " Sokin, samimiy va chuqur hissiy hikoya."],
            ['id' => 2, 'slug' => 'kok-sahro', 'title' => "Ko'k sahro", 'title_ru' => 'Sinyaya pustynya',
             'poster_path' => null, 'release_year' => 2024, 'access_level' => 'basic',
             'duration_seconds' => 5280, 'imdb_rating' => 8.2, 'views_count' => 25930,
             'genre' => 'Jangari', 'genre_slug' => 'action',
             'description' => "Cheksiz sahro ortida yo'qolgan karvonni qutqarish uchun yo'lga chiqqan" .
                 " tajribali qutqaruvchi butun bir shaharni larzaga solgan sirga duch keladi." .
                 " Tez sur'atli jangovar sahnalar va kutilmagan burilishlar."],
            ['id' => 3, 'slug' => 'yorqin-orzular', 'title' => 'Yorqin orzular', 'title_ru' => 'Yarkie mechty',
             'poster_path' => null, 'release_year' => 2026, 'access_level' => 'pro',
             'duration_seconds' => 7140, 'imdb_rating' => 8.8, 'views_count' => 41020,
             'genre' => 'Fantastika', 'genre_slug' => 'fantasy',
             'description' => "Kelajakda xotiralarni loyihalash texnologiyasi paydo bo'ladi —" .
                 " endi har kim o'z orzularini boshqalarga ko'rsatishi mumkin. Ammo bu ixtiro" .
                 " insoniyatning eng katta sirini ochib yuborishga tayyor. Katta byudjetli fantastika."],
            ['id' => 4, 'slug' => 'birinchi-vodiy', 'title' => 'Birinchi vodiy', 'title_ru' => 'Pervaya dolina',
             'poster_path' => null, 'release_year' => 2023, 'access_level' => 'free',
             'duration_seconds' => 4980, 'imdb_rating' => 7.1, 'views_count' => 9820,
             'genre' => 'Komediya', 'genre_slug' => 'comedy',
             'description' => "Shahar hayotidan charchagan oila tog' etagidagi eski vodiyga ko'chib o'tadi." .
                 " Qishloqdagi oddiy hayot ularning rejasini butunlay o'zgartirib yuboradi —" .
                 " kulgi va iliqlikka to'la komediya."],
            ['id' => 5, 'slug' => 'shamol-ovozi', 'title' => 'Shamol ovozi', 'title_ru' => 'Golos vetra',
             'poster_path' => null, 'release_year' => 2025, 'access_level' => 'basic',
             'duration_seconds' => 5760, 'imdb_rating' => 7.6, 'views_count' => 15340,
             'genre' => 'Triller', 'genre_slug' => 'thriller',
             'description' => "O'rmon chekkasidagi kichik radiostansiyada ishlaydigan jurnalist tungi" .
                 " eshittirishda g'alati ovoz eshitadi. Har kechada takrorlanadigan bu signal —" .
                 " yillar avval yopilgan ishning kaliti. Psixologik triller."],
            ['id' => 6, 'slug' => 'kichkina-oy', 'title' => 'Kichkina oy', 'title_ru' => 'Malenkaya luna',
             'poster_path' => null, 'release_year' => 2024, 'access_level' => 'free',
             'duration_seconds' => 3660, 'imdb_rating' => 8.0, 'views_count' => 32010,
             'genre' => 'Multfilm', 'genre_slug' => 'animation',
             'description' => "Osmondagi eng kichkina oy yulduzlar orasida o'z joyini topishga harakat" .
                 " qiladi. Butun oila uchun mo'ljallangan, rang-barang va mehribon animatsiya."],
        ];

        if ($q !== '') {
            $needle = mb_strtolower($q);
            $all = array_values(array_filter($all, static function (array $m) use ($needle): bool {
                return str_contains(mb_strtolower($m['title']), $needle)
                    || str_contains(mb_strtolower((string) $m['title_ru']), $needle);
            }));
        }
        if ($genre !== '') {
            $all = array_values(array_filter(
                $all,
                static fn (array $m): bool => $m['genre_slug'] === $genre
            ));
        }

        usort($all, static fn (array $a, array $b): int => $b['views_count'] <=> $a['views_count']);

        return array_slice($all, max(0, ($page - 1) * $perPage), $perPage);
    }

    /** @return array<int, array<string, mixed>> */
    private static function demoSeries(string $q, int $page, int $perPage): array
    {
        $all = [
            ['id' => 1, 'slug' => 'yulduzlar-yoli', 'title' => "Yulduzlar yo'li", 'title_ru' => 'Put zvezd',
             'poster_path' => null, 'release_year' => 2025, 'access_level' => 'pro',
             'views_count' => 52130, 'seasons_count' => 2, 'episodes_count' => 16],
            ['id' => 2, 'slug' => 'kechki-shahar', 'title' => 'Kechki shahar', 'title_ru' => 'Vecherniy gorod',
             'poster_path' => null, 'release_year' => 2024, 'access_level' => 'basic',
             'views_count' => 38470, 'seasons_count' => 1, 'episodes_count' => 10],
            ['id' => 3, 'slug' => 'nomalum-yol', 'title' => "Noma'lum yo'l", 'title_ru' => 'Neizvestniy put',
             'poster_path' => null, 'release_year' => 2026, 'access_level' => 'free',
             'views_count' => 12640, 'seasons_count' => 1, 'episodes_count' => 8],
        ];

        if ($q !== '') {
            $needle = mb_strtolower($q);
            $all = array_values(array_filter($all, static fn (array $s): bool =>
                str_contains(mb_strtolower($s['title']), $needle)
                || str_contains(mb_strtolower((string) $s['title_ru']), $needle)));
        }

        return array_slice($all, max(0, ($page - 1) * $perPage), $perPage);
    }
}

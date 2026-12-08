<?php

declare(strict_types=1);

namespace KinoBot\Controllers;

use KinoBot\Core\Auth;
use KinoBot\Core\Config;
use KinoBot\Core\Db;
use KinoBot\Core\View;
use KinoBot\Models\Catalog;
use KinoBot\Models\Favorite;

final class MovieController
{
    public function show(array $params): void
    {
        $slug = (string) ($params['slug'] ?? '');
        $movie = Catalog::movieBySlug($slug);
        if ($movie === null) {
            http_response_code(404);
            View::render('error', [
                'title' => 'Topilmadi',
                'code' => 404,
                'message' => 'Bunday kino mavjud emas.',
            ], 'layout');
            return;
        }

        $userId = Auth::id();
        View::render('movie', [
            'title' => $movie['title'] . ' — ' . Config::get('app_name'),
            'movie' => $movie,
            'isFavorite' => $userId !== null && Favorite::has($userId, (int) $movie['id']),
            'user' => Auth::user(),
        ]);
    }

    public function series(array $params): void
    {
        $slug = (string) ($params['slug'] ?? '');
        $show = Catalog::seriesBySlug($slug);
        if ($show === null) {
            http_response_code(404);
            View::render('error', [
                'title' => 'Topilmadi',
                'code' => 404,
                'message' => 'Bunday serial mavjud emas.',
            ], 'layout');
            return;
        }

        View::render('series', [
            'title' => $show['title'] . ' — ' . Config::get('app_name'),
            'show' => $show,
            'user' => Auth::user(),
        ]);
    }

    /** POST /api/favorites/toggle  (requires a verified session) */
    public function toggleFavorite(array $params = []): void
    {
        $user = Auth::requireUser();
        $payload = self::payload();

        if (!Auth::checkCsrf($payload['csrf'] ?? null, 'default')) {
            return; // uniform 404 already emitted
        }

        $movieId = (int) ($payload['movie_id'] ?? 0);
        if ($movieId <= 0) {
            View::json(['detail' => 'Not Found'], 404);
            return;
        }

        $favorite = Favorite::toggle((int) $user['id'], $movieId);
        View::json([
            'ok' => true,
            'favorite' => $favorite,
            'total' => count(Favorite::listForUser((int) $user['id'])),
        ]);
    }

    /** GET /api/favorites */
    public function favorites(array $params = []): void
    {
        $user = Auth::requireUser();
        View::json([
            'ok' => true,
            'items' => Favorite::listForUser((int) $user['id']),
            'db' => Db::isReady(),
        ]);
    }

    private static function payload(): array
    {
        $raw = file_get_contents('php://input') ?: '';
        $decoded = json_decode($raw, true);

        return is_array($decoded) ? $decoded : $_POST;
    }
}

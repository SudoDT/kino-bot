<?php

declare(strict_types=1);

namespace KinoBot\Controllers;

use KinoBot\Core\Auth;
use KinoBot\Core\Config;
use KinoBot\Core\Db;
use KinoBot\Core\View;
use KinoBot\Models\Catalog;

final class HomeController
{
    public function index(array $params = []): void
    {
        $movies = Catalog::movies('', '', 1, 8);
        $series = Catalog::series('', 1, 6);
        $genres = Catalog::genres();
        $stats = Catalog::stats();

        View::render('home', [
            'title' => Config::get('app_name') . ' — ' . Config::get('app_tagline'),
            'nav' => 'home',
            'hero' => $movies[0] ?? null,
            'movies' => $movies,
            'series' => $series,
            'genres' => $genres,
            'stats' => $stats,
            'dbReady' => Db::isReady(),
            'user' => Auth::user(),
        ]);
    }
}

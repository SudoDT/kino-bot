<?php

declare(strict_types=1);

namespace KinoBot\Controllers;

use KinoBot\Core\Auth;
use KinoBot\Core\Config;
use KinoBot\Core\View;
use KinoBot\Models\Catalog;

final class CatalogController
{
    private const PER_PAGE = 12;

    public function index(array $params = []): void
    {
        $q = trim((string) ($_GET['q'] ?? ''));
        $genre = trim((string) ($_GET['genre'] ?? ''));
        $page = max(1, (int) ($_GET['page'] ?? 1));

        $movies = Catalog::movies($q, $genre, $page, self::PER_PAGE);

        View::render('catalog', [
            'title' => 'Kinolar — ' . Config::get('app_name'),
            'nav' => 'catalog',
            'heading' => 'Kinolar',
            'kind' => 'movie',
            'items' => $movies,
            'genres' => Catalog::genres(),
            'q' => $q,
            'genre' => $genre,
            'page' => $page,
            'hasNext' => count($movies) === self::PER_PAGE,
            'user' => Auth::user(),
        ]);
    }

    public function series(array $params = []): void
    {
        $q = trim((string) ($_GET['q'] ?? ''));
        $page = max(1, (int) ($_GET['page'] ?? 1));

        $items = Catalog::series($q, $page, self::PER_PAGE);

        View::render('catalog', [
            'title' => 'Seriallar — ' . Config::get('app_name'),
            'nav' => 'series',
            'heading' => 'Seriallar',
            'kind' => 'series',
            'items' => $items,
            'genres' => Catalog::genres(),
            'q' => $q,
            'genre' => '',
            'page' => $page,
            'hasNext' => count($items) === self::PER_PAGE,
            'user' => Auth::user(),
        ]);
    }

    public function search(array $params = []): void
    {
        $q = trim((string) ($_GET['q'] ?? ''));

        $movies = $q === '' ? [] : Catalog::movies($q, '', 1, 12);
        $series = $q === '' ? [] : Catalog::series($q, 1, 6);

        View::render('search', [
            'title' => 'Qidiruv — ' . Config::get('app_name'),
            'nav' => 'search',
            'q' => $q,
            'movies' => $movies,
            'series' => $series,
            'user' => Auth::user(),
        ]);
    }
}

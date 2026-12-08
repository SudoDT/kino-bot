<?php

declare(strict_types=1);

namespace KinoBot\Core;

/**
 * Minimal view renderer with layout support and auto-escaping helpers.
 *
 * Views live in app/Views/*.php. No template engine: plain PHP keeps the shared
 * host happy (no Composer, no compiled cache directory).
 */
final class View
{
    private static array $shared = [];

    public static function share(string $key, mixed $value): void
    {
        self::$shared[$key] = $value;
    }

    public static function render(string $view, array $data = [], string $layout = 'layout'): void
    {
        $data = array_merge(self::$shared, $data);
        $data['app_name'] = Config::get('app_name');
        $data['app_tagline'] = Config::get('app_tagline');
        // Which bottom-nav tab is active. Views may override; the layout turns it
        // into body[data-nav] so the highlight is correct before JS runs.
        $data['nav'] = $data['nav'] ?? '';

        $content = self::capture($view, $data);

        if ($layout === '') {
            echo $content;
            return;
        }

        $data['content'] = $content;
        echo self::capture($layout, $data);
    }

    public static function capture(string $view, array $data = []): string
    {
        $file = Config::root() . '/app/Views/' . $view . '.php';
        if (!is_file($file)) {
            return '<!-- missing view: ' . Config::e($view) . ' -->';
        }
        extract($data, EXTR_SKIP);
        ob_start();
        try {
            require $file;
        } finally {
            $output = (string) ob_get_clean();
        }
        return $output;
    }

    /** JSON response helper with the security headers already set in index.php. */
    public static function json(mixed $payload, int $status = 200): void
    {
        http_response_code($status);
        header('Content-Type: application/json; charset=utf-8');
        header('Cache-Control: no-store');
        echo json_encode($payload, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES);
    }

    public static function redirect(string $path, int $status = 302): void
    {
        header('Location: ' . Config::url($path), true, $status);
    }
}

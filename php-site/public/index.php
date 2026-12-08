<?php
/**
 * KinoBot — PHP 8.3 front controller.
 *
 * Shared hosting has no Composer/vendor dir, so this is a tiny hand-rolled MVC:
 *   public/index.php  ->  app/Core/Router  ->  app/Controllers/*  ->  views/*
 *
 * Deployed to: /www/site.example.com (FTP root on the PHP host).
 */

declare(strict_types=1);

if (PHP_VERSION_ID < 80100) {
    http_response_code(500);
    exit('KinoBot requires PHP 8.1 or newer');
}

// Support both layouts:
//   * development: public/index.php  -> app/ sits one level up
//   * shared host: docroot/index.php -> app/ sits next to index.php (flat deploy)
define(
    'KB_ROOT',
    is_dir(__DIR__ . '/app') ? __DIR__ : dirname(__DIR__)
);
define('KB_START', microtime(true));

// Tiny PSR-4 style autoloader: KinoBot\Core\Config -> app/Core/Config.php
// Shared hosting has no Composer, so this replaces vendor/autoload.php.
spl_autoload_register(static function (string $class): void {
    $prefix = 'KinoBot\\';
    if (!str_starts_with($class, $prefix)) {
        return;
    }
    $relative = str_replace('\\', '/', substr($class, strlen($prefix)));
    $file = KB_ROOT . '/app/' . $relative . '.php';
    if (is_file($file)) {
        require $file;
    }
});

// PHP extension shims first: this host has no mbstring.
require KB_ROOT . '/app/Core/Compat.php';
require KB_ROOT . '/app/Core/Config.php';
require KB_ROOT . '/app/Core/Logger.php';
require KB_ROOT . '/app/Core/Crypto.php';
require KB_ROOT . '/app/Core/Store.php';
require KB_ROOT . '/app/Core/AuditLog.php';
require KB_ROOT . '/app/Core/RateLimit.php';
require KB_ROOT . '/app/Core/Csrf.php';
require KB_ROOT . '/app/Core/Totp.php';
require KB_ROOT . '/app/Core/Rbac.php';
require KB_ROOT . '/app/Core/Db.php';
require KB_ROOT . '/app/Core/View.php';
require KB_ROOT . '/app/Core/SessionGuard.php';
require KB_ROOT . '/app/Core/TokenService.php';
require KB_ROOT . '/app/Core/Auth.php';
require KB_ROOT . '/app/Core/AdminAuth.php';
require KB_ROOT . '/app/Core/Router.php';
require KB_ROOT . '/app/Core/Telegram.php';
require KB_ROOT . '/app/Models/Catalog.php';
require KB_ROOT . '/app/Models/Favorite.php';
require KB_ROOT . '/app/Controllers/HomeController.php';
require KB_ROOT . '/app/Controllers/CatalogController.php';
require KB_ROOT . '/app/Controllers/MovieController.php';
require KB_ROOT . '/app/Controllers/AuthController.php';
require KB_ROOT . '/app/Controllers/AdminController.php';
require KB_ROOT . '/app/Controllers/SecurityController.php';

\KinoBot\Core\Config::init(KB_ROOT);

// --- central logging: every PHP error, warning and fatal goes to storage/logs ---
error_reporting(E_ALL);
ini_set('display_errors', \KinoBot\Core\Config::isDebug() ? '1' : '0');
ini_set('log_errors', '1');

set_error_handler(static function (int $severity, string $message, string $file = '', int $line = 0): bool {
    // Respect the @-operator and the configured level: silenced issues stay silent.
    if (!(error_reporting() & $severity)) {
        return false;
    }

    $level = match ($severity) {
        E_ERROR, E_USER_ERROR, E_CORE_ERROR, E_COMPILE_ERROR => 'critical',
        E_WARNING, E_USER_WARNING, E_CORE_WARNING, E_COMPILE_WARNING => 'warning',
        E_NOTICE, E_USER_NOTICE, E_DEPRECATED, E_USER_DEPRECATED => 'notice',
        default => 'error',
    };

    \KinoBot\Core\Logger::log('error', $level, $message, [
        'file' => str_replace(KB_ROOT, '', $file),
        'line' => $line,
        'severity' => $severity,
    ]);

    return false;   // let PHP's own handler do its work too
});

// Fatal errors never reach set_error_handler; capture them at shutdown.
register_shutdown_function(static function (): void {
    $error = error_get_last();
    if ($error === null) {
        return;
    }
    if (!in_array($error['type'], [E_ERROR, E_PARSE, E_CORE_ERROR, E_COMPILE_ERROR], true)) {
        return;
    }

    \KinoBot\Core\Logger::log('error', 'critical', 'fatal: ' . $error['message'], [
        'file' => str_replace(KB_ROOT, '', $error['file']),
        'line' => $error['line'],
        'type' => $error['type'],
    ]);
});

// Sessions, CSRF and the audit trail must exist before any controller runs.
\KinoBot\Core\Auth::boot();

// --- harden the response ----------------------------------------------------
header('X-Content-Type-Options: nosniff');
header('Referrer-Policy: strict-origin-when-cross-origin');
header('X-Frame-Options: SAMEORIGIN');
header('Permissions-Policy: geolocation=(), microphone=(), camera=()');
header("Content-Security-Policy: default-src 'self'; img-src 'self' data: https:; "
    . "media-src 'self' blob: https:; script-src 'self' 'unsafe-inline' https://telegram.org; "
    . "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
    . "font-src 'self' data: https://fonts.gstatic.com; connect-src 'self'; "
    . "frame-ancestors 'self' https://web.telegram.org https://*.telegram.org");
header('X-Kinobot: php-' . PHP_MAJOR_VERSION . '.' . PHP_MINOR_VERSION);

$router = new \KinoBot\Core\Router();

// Reached directly as /index.php? Treat it as "/" so the front controller is
// reachable on hosts that expose the file instead of the pretty URL.
$requestPath = parse_url($_SERVER['REQUEST_URI'] ?? '/', PHP_URL_PATH) ?: '/';
if ($requestPath === '/index.php') {
    $requestPath = '/';
}

// --- public pages -----------------------------------------------------------
$router->get('/', [\KinoBot\Controllers\HomeController::class, 'index']);
$router->get('/catalog', [\KinoBot\Controllers\CatalogController::class, 'index']);
$router->get('/series', [\KinoBot\Controllers\CatalogController::class, 'series']);
$router->get('/search', [\KinoBot\Controllers\CatalogController::class, 'search']);
$router->get('/movie/{slug}', [\KinoBot\Controllers\MovieController::class, 'show']);
$router->get('/series/{slug}', [\KinoBot\Controllers\MovieController::class, 'series']);

// --- auth -------------------------------------------------------------------
$router->post('/auth/telegram', [\KinoBot\Controllers\AuthController::class, 'telegram']);
$router->post('/auth/logout', [\KinoBot\Controllers\AuthController::class, 'logout']);
$router->get('/me', [\KinoBot\Controllers\AuthController::class, 'me']);
$router->post('/auth/refresh', [\KinoBot\Controllers\AuthController::class, 'refresh']);
$router->get('/auth/session', [\KinoBot\Controllers\AuthController::class, 'session']);

// --- security centre (admin, requires step-up) -------------------------------
$router->post('/security/step-up', [\KinoBot\Controllers\SecurityController::class, 'stepUp']);
$router->post('/security/step-up/reset', [\KinoBot\Controllers\SecurityController::class, 'revoke']);
$router->post('/security/totp/begin', [\KinoBot\Controllers\SecurityController::class, 'beginTotp']);
$router->post('/security/totp/confirm', [\KinoBot\Controllers\SecurityController::class, 'confirmTotp']);
$router->post('/security/totp/disable', [\KinoBot\Controllers\SecurityController::class, 'disableTotp']);
$router->post('/security/recovery/issue', [\KinoBot\Controllers\SecurityController::class, 'issueRecovery']);
$router->post('/security/recovery/use', [\KinoBot\Controllers\SecurityController::class, 'useRecovery']);
$router->get('/security/audit', [\KinoBot\Controllers\SecurityController::class, 'audit']);
$router->get('/security/logs', [\KinoBot\Controllers\SecurityController::class, 'logs']);
$router->post('/security/user/ban', [\KinoBot\Controllers\SecurityController::class, 'banUser']);
$router->post('/security/user/unban', [\KinoBot\Controllers\SecurityController::class, 'unbanUser']);
$router->post('/security/user/role', [\KinoBot\Controllers\SecurityController::class, 'setRole']);

// --- favourites (JSON API, needs a verified session) ------------------------
$router->post('/api/favorites/toggle', [\KinoBot\Controllers\MovieController::class, 'toggleFavorite']);
$router->get('/api/favorites', [\KinoBot\Controllers\MovieController::class, 'favorites']);

// --- admin ------------------------------------------------------------------
$router->get('/admin', [\KinoBot\Controllers\AdminController::class, 'dashboard']);
$router->post('/admin/login', [\KinoBot\Controllers\AdminController::class, 'login']);
$router->post('/admin/logout', [\KinoBot\Controllers\AdminController::class, 'logout']);
$router->post('/admin/movie/save', [\KinoBot\Controllers\AdminController::class, 'saveMovie']);
$router->post('/admin/movie/delete', [\KinoBot\Controllers\AdminController::class, 'deleteMovie']);

// --- health / diagnostics ---------------------------------------------------
$router->get('/health', static function (): void {
    header('Content-Type: application/json; charset=utf-8');
    echo json_encode([
        'status' => 'ok',
        'app' => 'KinoBot PHP',
        'php' => PHP_VERSION,
        'db' => \KinoBot\Core\Db::isReady(),
        'logs' => [
            'root' => 'storage/logs',
            'bytes' => \KinoBot\Core\Logger::totalBytes(),
            'channels' => count(\KinoBot\Core\Logger::CHANNELS),
        ],
        'time' => gmdate('c'),
    ], JSON_UNESCAPED_SLASHES);
});

try {
    $router->dispatch($_SERVER['REQUEST_METHOD'] ?? 'GET', $requestPath);
} catch (\Throwable $e) {
    \KinoBot\Core\Logger::log('error', 'critical', $e->getMessage(), [
        'class' => get_class($e),
        'file' => str_replace(KB_ROOT, '', $e->getFile()),
        'line' => $e->getLine(),
        'trace' => array_slice(explode("\n", $e->getTraceAsString()), 0, 12),
    ]);
    http_response_code(500);

    // Never leak internals in production; developers get the real reason.
    if (\KinoBot\Core\Config::isDebug()) {
        header('Content-Type: text/plain; charset=utf-8');
        echo 'EXCEPTION: ' . get_class($e) . ': ' . $e->getMessage() . "\n";
        echo 'at ' . $e->getFile() . ':' . $e->getLine() . "\n\n";
        echo $e->getTraceAsString();
        exit;
    }

    \KinoBot\Core\View::render('error', [
        'title' => 'Xatolik',
        'code' => 500,
        'message' => 'Ichki xatolik. Keyinroq urinib ko\'ring.',
    ], 'layout');
}

// One access line per request, written last so the status code is final.
\KinoBot\Core\Logger::request(http_response_code() ?: 200, KB_START);

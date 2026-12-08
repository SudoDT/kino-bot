<?php

declare(strict_types=1);

namespace KinoBot\Controllers;

use KinoBot\Core\AdminAuth;
use KinoBot\Core\AuditLog;
use KinoBot\Core\Auth;
use KinoBot\Core\Config;
use KinoBot\Core\Csrf;
use KinoBot\Core\Db;
use KinoBot\Core\Logger;
use KinoBot\Core\Rbac;
use KinoBot\Core\SessionGuard;
use KinoBot\Core\View;
use KinoBot\Models\Catalog;

/**
 * Admin panel.
 *
 * Two independent gates protect every action:
 *   1. role    — the Telegram id must resolve to ADMIN/OWNER via Rbac;
 *   2. step-up — a fresh password + TOTP challenge inside the last 15 minutes.
 * A hidden button is never a control: unauthorised callers get the same 404 as
 * an unknown path.
 */
final class AdminController
{
    public function dashboard(array $params = []): void
    {
        if (!Auth::isAdmin()) {
            http_response_code(404);
            View::render('error', [
                'title' => 'Topilmadi',
                'code' => 404,
                'message' => 'Sahifa topilmadi.',
            ], 'layout');
            return;
        }

        View::render('admin', [
            'title' => 'Admin — ' . Config::get('app_name'),
            'user' => Auth::user(),
            'role' => Auth::role(),
            'csrf' => Csrf::token('admin'),
            'csrfStepUp' => Csrf::token('stepup'),
            'stepUp' => AdminAuth::stepUpRemaining(),
            'totpEnrolled' => AdminAuth::totpEnrolled((int) Auth::id()),
            'session' => SessionGuard::info(),
            'audit' => AuditLog::recent(20),
            'stats' => Catalog::stats(),
            'movies' => Catalog::movies('', '', 1, 50),
            'dbReady' => Db::isReady(),
        ]);
    }

    /** POST /admin/login — legacy form; now requires password + optional TOTP. */
    public function login(array $params = []): void
    {
        $user = Auth::user();
        if ($user === null) {
            View::json(['detail' => 'Not Found'], 404);
            return;
        }

        $payload = self::payload();
        if (!Auth::checkCsrf($payload['csrf'] ?? null, 'stepup')) {
            return;
        }

        $result = AdminAuth::elevate(
            (int) $user['id'],
            (string) ($payload['password'] ?? ''),
            (string) ($payload['code'] ?? '')
        );

        if (!$result['ok']) {
            View::json([
                'ok' => false,
                'error' => $result['reason'] === 'totp_required' ? 'TOTP kodini kiriting' : 'Tasdiqlanmadi',
            ], 401);
            return;
        }

        View::redirect('/admin');
    }

    public function logout(array $params = []): void
    {
        AdminAuth::revokeStepUp();
        Auth::logout('admin');
        View::redirect('/');
    }

    /** POST /admin/movie/save */
    public function saveMovie(array $params = []): void
    {
        $admin = AdminAuth::guardWrite('admin');
        if (!Rbac::can((string) $admin['role'], 'content.edit')) {
            View::json(['detail' => 'Not Found'], 404);
            return;
        }
        if (!Db::isReady()) {
            View::json([
                'ok' => false,
                'error' => 'Baza sozlanmagan (config.php da db_dsn ni to\'ldiring)',
            ], 409);
            return;
        }

        $payload = self::payload();
        $id = (int) ($payload['id'] ?? 0);
        $title = trim((string) ($payload['title'] ?? ''));
        $slug = trim((string) ($payload['slug'] ?? ''));
        $year = (int) ($payload['release_year'] ?? 0);
        $access = (string) ($payload['access_level'] ?? 'free');

        if ($title === '' || !preg_match('/^[a-z0-9\-]{2,120}$/', $slug)) {
            View::json(['ok' => false, 'error' => 'Sarlavha yoki slug noto\'g\'ri'], 422);
            return;
        }
        if (!in_array($access, ['free', 'basic', 'pro'], true)) {
            View::json(['ok' => false, 'error' => 'Kirish darajasi noto\'g\'ri'], 422);
            return;
        }

        if ($id > 0) {
            Db::exec(
                'UPDATE movies SET title = :t, release_year = :y, access_level = :a WHERE id = :id',
                [':t' => $title, ':y' => $year ?: null, ':a' => $access, ':id' => $id]
            );
        } else {
            Db::exec(
                'INSERT INTO movies (slug, title, release_year, access_level, status, created_at)
                 VALUES (:s, :t, :y, :a, \'draft\', NOW())',
                [':s' => $slug, ':t' => $title, ':y' => $year ?: null, ':a' => $access]
            );
        }

        AuditLog::record('data.write', [
            'action' => $id > 0 ? 'movie.update' : 'movie.create',
            'slug' => $slug,
            'by' => (int) $admin['id'],
        ]);
        Logger::log('admin', 'info', 'movie saved', [
            'action' => $id > 0 ? 'update' : 'create',
            'slug' => $slug,
            'movie_id' => $id,
            'by' => (int) $admin['id'],
        ]);
        View::redirect('/admin');
    }

    /** POST /admin/movie/delete */
    public function deleteMovie(array $params = []): void
    {
        $admin = AdminAuth::guardWrite('admin');
        if (!Rbac::can((string) $admin['role'], 'content.delete')) {
            View::json(['detail' => 'Not Found'], 404);
            return;
        }

        $payload = self::payload();
        $id = (int) ($payload['id'] ?? 0);
        if ($id > 0 && Db::isReady()) {
            Db::exec('DELETE FROM movies WHERE id = :id', [':id' => $id]);
            AuditLog::record('data.write', [
                'action' => 'movie.delete',
                'movie_id' => $id,
                'by' => (int) $admin['id'],
            ]);
            Logger::log('admin', 'warning', 'movie deleted', [
                'movie_id' => $id,
                'by' => (int) $admin['id'],
            ]);
        }
        View::redirect('/admin');
    }

    private static function payload(): array
    {
        $raw = file_get_contents('php://input') ?: '';
        $decoded = json_decode($raw, true);

        return is_array($decoded) ? $decoded : $_POST;
    }
}

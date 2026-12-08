<?php

declare(strict_types=1);

namespace KinoBot\Controllers;

use KinoBot\Core\AdminAuth;
use KinoBot\Core\AuditLog;
use KinoBot\Core\Auth;
use KinoBot\Core\Csrf;
use KinoBot\Core\SessionGuard;
use KinoBot\Core\View;

final class AuthController
{
    /**
     * POST /auth/telegram  { initData }
     *
     * The only login path: the signature is verified server-side with the bot
     * token, replay-protected and rate limited, so identity never comes from the
     * request body.
     */
    public function telegram(array $params = []): void
    {
        $payload = self::payload();
        $initData = (string) ($payload['initData'] ?? $payload['init_data'] ?? '');

        $result = Auth::loginWithInitData($initData, 'webapp');

        if (!$result['ok']) {
            // Uniform 404 for rejected credentials: no oracle about the endpoint.
            if (in_array($result['reason'], ['replayed_init_data', 'locked_out', 'rate_limited'], true)) {
                if ($result['retry_after'] > 0) {
                    header('Retry-After: ' . $result['retry_after']);
                }
                View::json(['detail' => 'Too Many Requests'], $result['retry_after'] > 0 ? 429 : 404);
                return;
            }
            View::json(['detail' => 'Not Found'], 404);
            return;
        }

        View::json([
            'ok' => true,
            'user' => Auth::user(),
            'role' => Auth::role(),
            'capabilities' => self::capabilitiesFor(Auth::role()),
            'csrf' => Csrf::token('default'),
            'csrf_admin' => Auth::isAdmin() ? Csrf::token('admin') : null,
            'step_up' => AdminAuth::stepUpRemaining(),
            'session' => SessionGuard::info(),
        ]);
    }

    public function me(array $params = []): void
    {
        $user = Auth::user();
        if ($user === null) {
            View::json(['detail' => 'Not Found'], 404);
            return;
        }

        View::json([
            'ok' => true,
            'user' => $user,
            'role' => Auth::role(),
            'capabilities' => self::capabilitiesFor(Auth::role()),
            'csrf' => Csrf::token('default'),
            'csrf_admin' => Auth::isAdmin() ? Csrf::token('admin') : null,
            'step_up' => AdminAuth::stepUpRemaining(),
            'session' => SessionGuard::info(),
        ]);
    }

    /**
     * POST /auth/refresh  { initData }
     *
     * Re-issues the session for an already logged-in user using a fresh initData
     * payload (Telegram rotates it when the Mini App is reopened). A missing or
     * invalid payload keeps the current session untouched.
     */
    public function refresh(array $params = []): void
    {
        $payload = self::payload();
        $initData = (string) ($payload['initData'] ?? $payload['init_data'] ?? '');

        if ($initData === '') {
            View::json(['detail' => 'Not Found'], 404);
            return;
        }

        $result = Auth::loginWithInitData($initData, 'refresh');
        if (!$result['ok']) {
            if ($result['retry_after'] > 0) {
                header('Retry-After: ' . $result['retry_after']);
            }
            View::json(['detail' => 'Not Found'], 404);
            return;
        }

        View::json([
            'ok' => true,
            'user' => Auth::user(),
            'role' => Auth::role(),
            'csrf' => Csrf::token('default'),
            'csrf_admin' => Auth::isAdmin() ? Csrf::token('admin') : null,
            'session' => SessionGuard::info(),
        ]);
    }

    /** GET /auth/session — cheap state probe for the frontend. */
    public function session(array $params = []): void
    {
        $user = Auth::user();

        View::json([
            'ok' => true,
            'authenticated' => $user !== null,
            'role' => Auth::role(),
            'step_up' => AdminAuth::stepUpRemaining(),
            'session' => $user === null ? null : SessionGuard::info(),
        ]);
    }

    public function logout(array $params = []): void
    {
        $payload = self::payload();
        $token = $payload['csrf'] ?? null;

        if (!Auth::checkCsrf(is_string($token) ? $token : null)) {
            // checkCsrf only *reports*; the uniform 404 must be emitted here.
            View::json(['detail' => 'Not Found'], 404);
            return;
        }

        Auth::logout('user');
        View::json(['ok' => true]);
    }

    /** Capability map the frontend can gate UI on (server stays authoritative). */
    private static function capabilitiesFor(string $role): array
    {
        $map = [];
        foreach (\KinoBot\Core\Rbac::capabilities() as $capability => $required) {
            $map[$capability] = \KinoBot\Core\Rbac::can($role, $capability);
        }

        return $map;
    }

    private static function payload(): array
    {
        $raw = file_get_contents('php://input') ?: '';
        $decoded = json_decode($raw, true);

        return is_array($decoded) ? $decoded : $_POST;
    }
}

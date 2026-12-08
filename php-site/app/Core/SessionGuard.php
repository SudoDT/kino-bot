<?php

declare(strict_types=1);

namespace KinoBot\Core;

/**
 * Hardened session lifecycle.
 *
 * Defence in depth on top of PHP's own session handling:
 *
 *  * fingerprint binding   — a session id stolen from another browser fails;
 *  * idle + absolute timeouts — a forgotten Mini App tab cannot stay valid;
 *  * epoch invalidation    — raising `session_epoch` kills every live session;
 *  * signed identity       — a tampered $_SESSION payload is rejected.
 */
final class SessionGuard
{
    private const USER_KEY = 'kb_user';
    private const META_KEY = 'kb_meta';

    private static bool $booted = false;

    private static function idleTimeout(): int
    {
        return Config::int('session_idle_timeout', 7200, 300, 86400 * 7);
    }

    private static function absoluteTimeout(): int
    {
        return Config::int('session_lifetime', 86400, 1800, 86400 * 30);
    }

    public static function boot(): void
    {
        if (self::$booted) {
            return;
        }
        self::$booted = true;

        self::configureIni();
        self::startSession();
    }

    public static function configureIni(): void
    {
        if (session_status() === PHP_SESSION_ACTIVE) {
            return;
        }

        $secure = self::isHttps();
        @ini_set('session.use_strict_mode', '1');
        @ini_set('session.use_only_cookies', '1');
        @ini_set('session.use_trans_sid', '0');
        @ini_set('session.cookie_httponly', '1');
        @ini_set('session.cookie_samesite', 'Lax');
        @ini_set('session.cookie_secure', $secure ? '1' : '0');
        @ini_set('session.sid_length', '48');
        @ini_set('session.sid_bits_per_character', '5');
        @ini_set('session.gc_maxlifetime', (string) self::absoluteTimeout());

        session_name('kb_sid');
        session_set_cookie_params([
            'lifetime' => 0,
            'path' => '/',
            'secure' => $secure,
            'httponly' => true,
            'samesite' => 'Lax',
        ]);
    }

    public static function startSession(): bool
    {
        if (session_status() === PHP_SESSION_ACTIVE) {
            return true;
        }

        return @session_start();
    }

    public static function isHttps(): bool
    {
        if (!empty($_SERVER['HTTPS']) && strtolower((string) $_SERVER['HTTPS']) !== 'off') {
            return true;
        }
        if (strtolower((string) ($_SERVER['HTTP_X_FORWARDED_PROTO'] ?? '')) === 'https') {
            return true;
        }

        return (int) ($_SERVER['SERVER_PORT'] ?? 0) === 443;
    }

    /** Coarse client fingerprint: UA family + /16 (IPv4) or /48 (IPv6). */
    public static function fingerprint(): string
    {
        $ua = hash('sha256', self::uaFamily((string) ($_SERVER['HTTP_USER_AGENT'] ?? '')));
        $net = self::networkOf((string) ($_SERVER['REMOTE_ADDR'] ?? ''));

        return Crypto::sign('fp|' . $ua . '|' . $net, 'session');
    }

    /** Persist an authenticated identity with integrity protection. */
    public static function attach(array $user): void
    {
        self::startSession();
        session_regenerate_id(true);

        $now = time();
        $_SESSION[self::USER_KEY] = $user;
        $_SESSION[self::META_KEY] = [
            'fp' => self::fingerprint(),
            'created_at' => $now,
            'seen_at' => $now,
            'epoch' => self::currentEpoch(),
            'sid' => session_id(),
        ];
        $_SESSION[self::META_KEY]['sig'] = self::signPayload($user, $_SESSION[self::META_KEY]);
    }

    /** Remove the identity; optionally destroy the whole session. */
    public static function detach(bool $destroy = true): void
    {
        self::startSession();
        unset($_SESSION[self::USER_KEY], $_SESSION[self::META_KEY]);
        Csrf::flush();

        if (!$destroy) {
            return;
        }

        $_SESSION = [];
        if (ini_get('session.use_cookies')) {
            $params = session_get_cookie_params();
            setcookie(session_name(), '', [
                'expires' => time() - 42000,
                'path' => (string) ($params['path'] ?? '/'),
                'domain' => (string) ($params['domain'] ?? ''),
                'secure' => (bool) ($params['secure'] ?? false),
                'httponly' => true,
                'samesite' => 'Lax',
            ]);
        }
        @session_destroy();
        self::$booted = false;
    }

    /** The verified identity, or null when invalid/expired (destroys the session). */
    public static function user(): ?array
    {
        self::startSession();
        $user = $_SESSION[self::USER_KEY] ?? null;
        $meta = $_SESSION[self::META_KEY] ?? null;

        if (!is_array($user) || !is_array($meta) || empty($user['id'])) {
            return null;
        }

        $expected = self::signPayload($user, $meta);
        if (!hash_equals($expected, (string) ($meta['sig'] ?? ''))) {
            AuditLog::record('session.hijack_suspected', ['reason' => 'payload_signature']);
            Logger::log('auth', 'critical', 'session payload signature mismatch', [
                'uid' => (int) $user['id'],
            ]);
            self::detach(true);
            return null;
        }

        if (!hash_equals((string) ($meta['fp'] ?? ''), self::fingerprint())) {
            AuditLog::record('session.hijack_suspected', ['reason' => 'fingerprint', 'uid' => (int) $user['id']]);
            Logger::log('auth', 'warning', 'session fingerprint mismatch', [
                'uid' => (int) $user['id'],
            ]);
            self::detach(true);
            return null;
        }

        $now = time();
        $created = (int) ($meta['created_at'] ?? 0);
        $seen = (int) ($meta['seen_at'] ?? 0);

        if ($created > 0 && ($now - $created) > self::absoluteTimeout()) {
            AuditLog::record('session.expired', ['reason' => 'absolute', 'uid' => (int) $user['id']]);
            self::detach(true);
            return null;
        }
        if ($seen > 0 && ($now - $seen) > self::idleTimeout()) {
            AuditLog::record('session.expired', ['reason' => 'idle', 'uid' => (int) $user['id']]);
            self::detach(true);
            return null;
        }
        if ((int) ($meta['epoch'] ?? 0) !== self::currentEpoch()) {
            AuditLog::record('session.expired', ['reason' => 'epoch', 'uid' => (int) $user['id']]);
            self::detach(true);
            return null;
        }

        // Sliding refresh, written at most once a minute to avoid write storms.
        if (($now - $seen) >= 60) {
            $_SESSION[self::META_KEY]['seen_at'] = $now;
        }

        return $user;
    }

    /** Re-check the role against live config on every request. */
    public static function refreshRole(): ?array
    {
        $user = self::user();
        if ($user === null) {
            return null;
        }

        $role = Rbac::resolveRole((int) $user['id']);
        if (($user['role'] ?? '') !== $role) {
            $user['role'] = $role;
            $user['admin'] = Rbac::atLeast($role, Rbac::ADMIN);
            $_SESSION[self::USER_KEY] = $user;
            $_SESSION[self::META_KEY]['sig'] = self::signPayload($user, (array) $_SESSION[self::META_KEY]);
        }

        return $user;
    }

    /** Session metadata for the admin panel (no secrets). */
    public static function info(): array
    {
        self::startSession();
        $meta = $_SESSION[self::META_KEY] ?? [];
        if (!is_array($meta)) {
            return [];
        }
        $now = time();
        $created = (int) ($meta['created_at'] ?? 0);

        return [
            'created_at' => $created,
            'seen_at' => (int) ($meta['seen_at'] ?? 0),
            'expires_in' => max(0, $created + self::absoluteTimeout() - $now),
            'idle_in' => max(0, (int) ($meta['seen_at'] ?? 0) + self::idleTimeout() - $now),
            'fingerprint' => substr(hash('sha256', (string) ($meta['fp'] ?? '')), 0, 12),
        ];
    }

    private static function currentEpoch(): int
    {
        return Config::int('session_epoch', 1, 1);
    }

    /**
     * Signature over stable identity fields only — expiry refreshes must not
     * invalidate the signature on every request.
     */
    private static function signPayload(array $user, array $meta): string
    {
        $material = implode('|', [
            (string) ($user['id'] ?? ''),
            (string) ($user['role'] ?? ''),
            (string) ($meta['created_at'] ?? ''),
            (string) ($meta['sid'] ?? ''),
            (string) ($meta['epoch'] ?? ''),
        ]);

        return Crypto::sign($material . '|' . session_id(), 'session');
    }

    private static function uaFamily(string $ua): string
    {
        $ua = strtolower($ua);
        foreach (['telegram', 'edg', 'chrome', 'firefox', 'safari', 'opera', 'samsung'] as $family) {
            if (str_contains($ua, $family)) {
                return $family;
            }
        }

        return substr(hash('sha256', $ua), 0, 16);
    }

    private static function networkOf(string $ip): string
    {
        if ($ip === '' || filter_var($ip, FILTER_VALIDATE_IP) === false) {
            return 'unknown';
        }
        if (filter_var($ip, FILTER_VALIDATE_IP, FILTER_FLAG_IPV6)) {
            return implode(':', array_slice(explode(':', $ip), 0, 3)) . '::/48';
        }
        // Mobile networks roam inside a carrier block, so /16 tolerates an IP
        // change mid-session while still binding the cookie to one network.
        return implode('.', array_slice(explode('.', $ip), 0, 2)) . '.0.0/16';
    }
}

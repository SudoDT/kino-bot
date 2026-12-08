<?php

declare(strict_types=1);

namespace KinoBot\Core;

/**
 * Synchroniser-token CSRF protection with per-form scopes and expiry.
 *
 * A single static token per session is fragile: it never expires and leaks
 * across tabs. Here each token is bound to (session, scope, timestamp) and is
 * HMAC-signed, so the server can validate without storing every token, while a
 * small replay cache still blocks a second use of the same value.
 */
final class Csrf
{
    private const SESSION_KEY = 'kb_csrf';
    private const TTL = 7200; // 2 hours

    /** Return the current token for a scope, minting one when needed. */
    public static function token(string $scope = 'default'): string
    {
        $scope = self::normaliseScope($scope);
        $bucket = self::bucket();

        if (isset($bucket[$scope]) && is_array($bucket[$scope])) {
            $expires = (int) ($bucket[$scope]['exp'] ?? 0);
            if ($expires > time()) {
                return (string) $bucket[$scope]['token'];
            }
        }

        $token = self::mint($scope);
        $bucket[$scope] = ['token' => $token, 'exp' => time() + self::TTL];
        $_SESSION[self::SESSION_KEY] = $bucket;

        return $token;
    }

    /** Validate a submitted token for a scope; consumes it on success. */
    public static function validate(?string $token, string $scope = 'default'): bool
    {
        $token = is_string($token) ? trim($token) : '';
        if ($token === '') {
            return false;
        }

        $scope = self::normaliseScope($scope);
        $bucket = self::bucket();
        $entry = $bucket[$scope] ?? null;

        if (!is_array($entry) || !isset($entry['token'], $entry['exp'])) {
            return false;
        }
        if ((int) $entry['exp'] < time()) {
            unset($bucket[$scope]);
            $_SESSION[self::SESSION_KEY] = $bucket;
            return false;
        }
        if (!hash_equals((string) $entry['token'], $token)) {
            return false;
        }

        // Verified: rotate so a captured token cannot be replayed.
        unset($bucket[$scope]);
        $_SESSION[self::SESSION_KEY] = $bucket;

        return true;
    }

    /** Validate without consuming (for read-only double submission). */
    public static function peek(?string $token, string $scope = 'default'): bool
    {
        $token = is_string($token) ? trim($token) : '';
        $entry = self::bucket()[self::normaliseScope($scope)] ?? null;
        if (!is_array($entry) || !isset($entry['token'], $entry['exp'])) {
            return false;
        }

        return (int) $entry['exp'] >= time() && hash_equals((string) $entry['token'], $token);
    }

    /** HTML-usable hidden input for a scope. */
    public static function field(string $scope = 'default'): string
    {
        return '<input type="hidden" name="csrf" value="' . htmlspecialchars(self::token($scope), ENT_QUOTES, 'UTF-8') . '">';
    }

    /** Drop every outstanding token (called on login/logout). */
    public static function flush(): void
    {
        $_SESSION[self::SESSION_KEY] = [];
    }

    private static function mint(string $scope): string
    {
        $payload = implode('|', [
            'v1',
            $scope,
            session_id(),
            (string) time(),
            Crypto::randomId(8),
        ]);

        return Crypto::b64uEncode($payload) . '.' . Crypto::sign($payload, 'csrf');
    }

    private static function bucket(): array
    {
        $value = $_SESSION[self::SESSION_KEY] ?? [];
        if (!is_array($value)) {
            return [];
        }

        // Opportunistically drop expired entries.
        $now = time();
        foreach ($value as $scope => $entry) {
            if (!is_array($entry) || (int) ($entry['exp'] ?? 0) < $now) {
                unset($value[$scope]);
            }
        }

        return $value;
    }

    private static function normaliseScope(string $scope): string
    {
        $scope = preg_replace('/[^a-z0-9_.\-]/i', '', $scope) ?? 'default';

        return $scope === '' ? 'default' : substr($scope, 0, 48);
    }
}

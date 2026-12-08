<?php

declare(strict_types=1);

namespace KinoBot\Core;

/**
 * Cryptographic primitives used by the auth stack.
 *
 * Everything is derived from one server-side secret (`app_key`), so rotating a
 * single value invalidates every signature, token and session binding at once.
 * No PHP extension beyond core hash/hash_hmac/random_bytes is required, which
 * matters on this host (PHP 8.4 without mbstring/openssl guarantees).
 */
final class Crypto
{
    /** Purpose-separated keys: a token key can never be used as a session key. */
    private static array $keys = [];

    /**
     * Root secret. Falls back to a derived value so the app still boots on a
     * misconfigured host, but AuditLog flags it loudly.
     */
    public static function secret(): string
    {
        $key = (string) Config::get('app_key', '');
        if (strlen($key) >= 32) {
            return $key;
        }

        // Deterministic fallback: stable across requests, still server-side only.
        $material = (string) Config::get('bot_token', '')
            . '|' . (string) Config::get('base_url', '')
            . '|' . (string) Config::get('db_pass', '');

        return hash('sha256', 'kinobot-fallback-key|' . $material);
    }

    public static function hasStrongKey(): bool
    {
        return strlen((string) Config::get('app_key', '')) >= 32;
    }

    /** 32 raw bytes for HMAC, separated per purpose. */
    public static function key(string $purpose = 'core'): string
    {
        if (!isset(self::$keys[$purpose])) {
            self::$keys[$purpose] = hash_hmac(
                'sha256',
                'kinobot/' . $purpose . '/v1',
                self::secret(),
                true
            );
        }

        return self::$keys[$purpose];
    }

    /** Hex HMAC of a message for the given purpose. */
    public static function sign(string $message, string $purpose = 'core'): string
    {
        return hash_hmac('sha256', $message, self::key($purpose));
    }

    /** Constant-time signature check. */
    public static function verifySignature(string $message, string $signature, string $purpose = 'core'): bool
    {
        if ($signature === '') {
            return false;
        }

        return hash_equals(self::sign($message, $purpose), $signature);
    }

    /** URL-safe base64 without padding. */
    public static function b64uEncode(string $raw): string
    {
        return rtrim(strtr(base64_encode($raw), '+/', '-_'), '=');
    }

    public static function b64uDecode(string $encoded): ?string
    {
        $padded = strtr($encoded, '-_', '+/');
        $padded .= str_repeat('=', (4 - strlen($padded) % 4) % 4);
        $decoded = base64_decode($padded, true);

        return $decoded === false ? null : $decoded;
    }

    /** 256-bit identifier, hex encoded. */
    public static function randomId(int $bytes = 32): string
    {
        return bin2hex(random_bytes($bytes));
    }

    /** Short human-friendly code (no ambiguous characters). */
    public static function shortCode(int $length = 8): string
    {
        $alphabet = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789';
        $code = '';
        $max = strlen($alphabet) - 1;
        for ($i = 0; $i < $length; $i++) {
            $code .= $alphabet[random_int(0, $max)];
        }

        return $code;
    }

    /** Mask secrets before they reach a log line. */
    public static function redact(?string $value, int $keep = 4): string
    {
        $value = (string) $value;
        if (strlen($value) <= $keep) {
            return str_repeat('*', 8);
        }

        return substr($value, 0, $keep) . str_repeat('*', 8);
    }
}

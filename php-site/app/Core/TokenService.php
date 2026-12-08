<?php

declare(strict_types=1);

namespace KinoBot\Core;

/**
 * Signed, single-use tokens for flows that must not rely on the session:
 * step-up 2FA challenges, e-mail/Telegram magic links and admin invites.
 *
 * Format: base64url(JSON payload) . "." . base64url(HMAC)
 * The payload carries `exp`, `purpose`, `sub` and a random `jti`; every jti is
 * recorded on first use, which makes a token single-use even while it is still
 * inside its validity window.
 */
final class TokenService
{
    /** @return string the serialised token */
    public static function issue(string $purpose, string $subject, int $ttlSeconds, array $claims = []): string
    {
        $payload = [
            'p' => $purpose,
            's' => $subject,
            'j' => Crypto::randomId(16),
            'iat' => time(),
            'exp' => time() + max(30, $ttlSeconds),
        ] + array_intersect_key($claims, array_flip(['role', 'scope', 'meta']));

        $json = json_encode($payload, JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE) ?: '{}';
        $body = Crypto::b64uEncode($json);

        return $body . '.' . self::mac($body);
    }

    /**
     * Validate and consume a token.
     *
     * @return array{ok: bool, payload: array, reason: string}
     */
    public static function consume(string $token, string $purpose): array
    {
        $failed = ['ok' => false, 'payload' => [], 'reason' => 'invalid'];

        if (strlen($token) > 4096 || substr_count($token, '.') !== 1) {
            return $failed;
        }
        [$body, $signature] = explode('.', $token, 2);

        if (!hash_equals(self::mac($body), $signature)) {
            return ['ok' => false, 'payload' => [], 'reason' => 'bad_signature'];
        }

        $json = Crypto::b64uDecode($body);
        $payload = is_string($json) ? json_decode($json, true) : null;
        if (!is_array($payload) || !isset($payload['p'], $payload['s'], $payload['j'], $payload['exp'])) {
            return ['ok' => false, 'payload' => [], 'reason' => 'malformed'];
        }
        if (!hash_equals($purpose, (string) $payload['p'])) {
            return ['ok' => false, 'payload' => [], 'reason' => 'wrong_purpose'];
        }
        if ((int) $payload['exp'] < time()) {
            return ['ok' => false, 'payload' => [], 'reason' => 'expired'];
        }
        if ((int) ($payload['iat'] ?? 0) > time() + 120) {
            return ['ok' => false, 'payload' => [], 'reason' => 'from_future'];
        }

        $jti = (string) $payload['j'];
        if (Store::get('tokens', $jti) !== null) {
            return ['ok' => false, 'payload' => [], 'reason' => 'replayed'];
        }
        // Keep the jti for as long as the token could still be presented.
        Store::put('tokens', $jti, ['purpose' => $purpose, 'used_at' => time()], max(60, (int) $payload['exp'] - time() + 300));

        return ['ok' => true, 'payload' => $payload, 'reason' => 'ok'];
    }

    /** Peek without consuming (used to render a challenge page). */
    public static function peek(string $token, string $purpose): array
    {
        if (substr_count($token, '.') !== 1) {
            return ['ok' => false, 'payload' => [], 'reason' => 'invalid'];
        }
        [$body, $signature] = explode('.', $token, 2);
        if (!hash_equals(self::mac($body), $signature)) {
            return ['ok' => false, 'payload' => [], 'reason' => 'bad_signature'];
        }
        $json = Crypto::b64uDecode($body);
        $payload = is_string($json) ? json_decode($json, true) : null;
        if (!is_array($payload) || (string) ($payload['p'] ?? '') !== $purpose) {
            return ['ok' => false, 'payload' => [], 'reason' => 'malformed'];
        }
        if ((int) ($payload['exp'] ?? 0) < time()) {
            return ['ok' => false, 'payload' => [], 'reason' => 'expired'];
        }

        return ['ok' => true, 'payload' => $payload, 'reason' => 'ok'];
    }

    private static function mac(string $body): string
    {
        return Crypto::b64uEncode(Crypto::sign('v1|' . $body, 'token'));
    }
}

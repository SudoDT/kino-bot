<?php

declare(strict_types=1);

namespace KinoBot\Core;

/**
 * Telegram Mini App helpers.
 *
 * `initData` is the ONLY trusted identity source. The signature is verified here,
 * server-side, with the bot token (HMAC-SHA256, constant-time compare) — exactly
 * like the Python backend does, so a browser that only knows the URL cannot log in.
 */
final class Telegram
{
    /**
     * Validate Telegram.WebApp.initData.
     *
     * secret_key    = HMAC_SHA256(key="WebAppData", msg=BOT_TOKEN)
     * data_check    = sorted "key=value" pairs (excluding hash/signature) joined by \n
     * expected_hash = HMAC_SHA256(key=secret_key, msg=data_check)
     *
     * @return array{ok: bool, user: ?array, data: array, reason: string}
     */
    public static function validateInitData(string $initData, ?string $botToken = null, int $maxAge = 3600): array
    {
        $token = $botToken ?? (string) Config::get('bot_token', '');
        if ($token === '') {
            return ['ok' => false, 'user' => null, 'data' => [], 'reason' => 'bot_token_missing'];
        }
        if ($initData === '') {
            return ['ok' => false, 'user' => null, 'data' => [], 'reason' => 'empty_init_data'];
        }
        if (strlen($initData) > 8192) {
            return ['ok' => false, 'user' => null, 'data' => [], 'reason' => 'init_data_too_large'];
        }

        parse_str($initData, $pairs);
        if (!is_array($pairs) || $pairs === []) {
            return ['ok' => false, 'user' => null, 'data' => [], 'reason' => 'malformed_init_data'];
        }

        $receivedHash = isset($pairs['hash']) ? (string) $pairs['hash'] : '';
        if ($receivedHash === '') {
            return ['ok' => false, 'user' => null, 'data' => [], 'reason' => 'hash_missing'];
        }
        unset($pairs['hash'], $pairs['signature']);

        // --- replay protection ------------------------------------------------
        $authDate = isset($pairs['auth_date']) ? (int) $pairs['auth_date'] : 0;
        if ($authDate <= 0) {
            return ['ok' => false, 'user' => null, 'data' => [], 'reason' => 'invalid_auth_date'];
        }
        $now = time();
        if ($maxAge > 0 && ($now - $authDate) > $maxAge) {
            return ['ok' => false, 'user' => null, 'data' => [], 'reason' => 'init_data_expired'];
        }
        if (($authDate - $now) > 300) {
            return ['ok' => false, 'user' => null, 'data' => [], 'reason' => 'init_data_from_future'];
        }

        // --- signature --------------------------------------------------------
        $checkPairs = [];
        foreach ($pairs as $key => $value) {
            $checkPairs[(string) $key] = (string) $value;
        }
        ksort($checkPairs, SORT_STRING);
        $dataCheckString = implode("\n", array_map(
            static fn (string $k, string $v): string => $k . '=' . $v,
            array_keys($checkPairs),
            array_values($checkPairs)
        ));

        $secretKey = hash_hmac('sha256', $token, 'WebAppData', true);
        $calculated = hash_hmac('sha256', $dataCheckString, $secretKey);

        if (!hash_equals($calculated, $receivedHash)) {
            return ['ok' => false, 'user' => null, 'data' => [], 'reason' => 'invalid_hash'];
        }

        // --- user payload -----------------------------------------------------
        $user = null;
        if (isset($pairs['user']) && is_string($pairs['user'])) {
            $decoded = json_decode($pairs['user'], true);
            if (is_array($decoded) && isset($decoded['id'])) {
                $user = $decoded;
                $user['id'] = (int) $decoded['id'];
            }
        }
        if ($user === null || $user['id'] <= 0) {
            return ['ok' => false, 'user' => null, 'data' => [], 'reason' => 'user_missing'];
        }

        return ['ok' => true, 'user' => $user, 'data' => $pairs, 'reason' => 'ok'];
    }

    /** Display name for a Telegram user payload. */
    public static function displayName(array $user): string
    {
        $name = trim(($user['first_name'] ?? '') . ' ' . ($user['last_name'] ?? ''));
        if ($name !== '') {
            return $name;
        }
        if (!empty($user['username'])) {
            return '@' . $user['username'];
        }
        return 'Foydalanuvchi #' . (int) ($user['id'] ?? 0);
    }

    /** True when the account id resolves to ADMIN or higher (single source: Rbac). */
    public static function isAdmin(int $telegramId): bool
    {
        return Rbac::atLeast(Rbac::resolveRole($telegramId), Rbac::ADMIN);
    }
}

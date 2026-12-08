<?php

declare(strict_types=1);

namespace KinoBot\Core;

/**
 * RFC 6238 TOTP (the 6-digit code Google Authenticator shows).
 *
 * Used as a second factor for the admin area, so a stolen session cookie is not
 * enough to change the catalogue. Verification accepts a ±1 step drift (30s
 * each) and records every accepted code, which blocks replay of a still-valid
 * code by a second request.
 */
final class Totp
{
    public const DIGITS = 6;
    public const PERIOD = 30;
    public const ALGORITHM = 'sha1';

    /** Base32 alphabet (RFC 4648, no padding). */
    private const B32 = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567';

    /** Generate a fresh base32 secret (160 bit, the RFC 4226 recommendation). */
    public static function generateSecret(int $bytes = 20): string
    {
        return self::base32Encode(random_bytes($bytes));
    }

    /** otpauth:// URI for the enrolment QR code. */
    public static function provisioningUri(string $secret, string $account, string $issuer): string
    {
        $label = rawurlencode($issuer . ':' . $account);
        $query = http_build_query([
            'secret' => $secret,
            'issuer' => $issuer,
            'algorithm' => strtoupper(self::ALGORITHM),
            'digits' => self::DIGITS,
            'period' => self::PERIOD,
        ], '', '&', PHP_QUERY_RFC3986);

        return 'otpauth://totp/' . $label . '?' . $query;
    }

    /** Code for a given counter (defaults to now). */
    public static function code(string $secret, ?int $timestamp = null): string
    {
        $key = self::base32Decode($secret);
        if ($key === '') {
            return '';
        }
        $counter = intdiv($timestamp ?? time(), self::PERIOD);
        $binary = pack('N*', 0) . pack('N*', $counter);
        $hash = hash_hmac(self::ALGORITHM, $binary, $key, true);
        $offset = ord(substr($hash, -1)) & 0x0F;
        $value = unpack('N', substr($hash, $offset, 4))[1] & 0x7FFFFFFF;
        $modulo = 10 ** self::DIGITS;

        return str_pad((string) ($value % $modulo), self::DIGITS, '0', STR_PAD_LEFT);
    }

    /**
     * Verify a submitted code.
     *
     * @return array{ok: bool, counter: ?int, reason: string}
     */
    public static function verify(string $secret, string $submitted, string $subject = '', int $drift = 1): array
    {
        $submitted = preg_replace('/\D+/', '', $submitted) ?? '';
        if (strlen($submitted) !== self::DIGITS) {
            return ['ok' => false, 'counter' => null, 'reason' => 'format'];
        }
        $key = self::base32Decode($secret);
        if ($key === '') {
            return ['ok' => false, 'counter' => null, 'reason' => 'bad_secret'];
        }

        $now = time();
        for ($step = -$drift; $step <= $drift; $step++) {
            $timestamp = $now + ($step * self::PERIOD);
            $counter = intdiv($timestamp, self::PERIOD);
            if (!hash_equals(self::code($secret, $timestamp), $submitted)) {
                continue;
            }

            // Replay guard: the same counter may only be accepted once per subject.
            if ($subject !== '' && self::isReplayed($subject, $counter)) {
                return ['ok' => false, 'counter' => $counter, 'reason' => 'replayed'];
            }
            if ($subject !== '') {
                self::markUsed($subject, $counter);
            }

            return ['ok' => true, 'counter' => $counter, 'reason' => 'ok'];
        }

        return ['ok' => false, 'counter' => null, 'reason' => 'mismatch'];
    }

    /** Current remaining seconds in the active window (drives the UI countdown). */
    public static function secondsRemaining(): int
    {
        return self::PERIOD - (time() % self::PERIOD);
    }

    private static function isReplayed(string $subject, int $counter): bool
    {
        $state = Store::get('totp-used', $subject);
        if (!is_array($state)) {
            return false;
        }

        return (int) ($state['counter'] ?? 0) >= $counter;
    }

    private static function markUsed(string $subject, int $counter): void
    {
        // Two periods of retention cover the whole accepted drift window.
        Store::put('totp-used', $subject, ['counter' => $counter], self::PERIOD * 4);
    }

    public static function base32Encode(string $raw): string
    {
        $bits = '';
        foreach (str_split($raw) as $char) {
            $bits .= str_pad(decbin(ord($char)), 8, '0', STR_PAD_LEFT);
        }
        $out = '';
        foreach (str_split($bits, 5) as $chunk) {
            $chunk = str_pad($chunk, 5, '0', STR_PAD_RIGHT);
            $out .= self::B32[bindec($chunk)];
        }

        return $out;
    }

    public static function base32Decode(string $encoded): string
    {
        $encoded = strtoupper(preg_replace('/[^A-Z2-7]/i', '', $encoded) ?? '');
        if ($encoded === '') {
            return '';
        }
        $bits = '';
        foreach (str_split($encoded) as $char) {
            $index = strpos(self::B32, $char);
            if ($index === false) {
                return '';
            }
            $bits .= str_pad(decbin($index), 5, '0', STR_PAD_LEFT);
        }
        $out = '';
        foreach (str_split($bits, 8) as $byte) {
            if (strlen($byte) === 8) {
                $out .= chr(bindec($byte));
            }
        }

        return $out;
    }
}

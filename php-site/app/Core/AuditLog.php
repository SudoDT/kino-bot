<?php

declare(strict_types=1);

namespace KinoBot\Core;

/**
 * Append-only security audit trail.
 *
 * Each record is chained: `mac = HMAC(previous_mac + payload)`. Deleting or
 * editing any line breaks every later MAC, so tampering is detectable by
 * verifyChain() even though the file lives on shared hosting. Secrets are never
 * written — callers pass metadata and the sanitiser redacts the rest.
 */
final class AuditLog
{
    private const MAX_BYTES = 5_242_880; // 5 MB, then rotate once

    public const EVENTS = [
        'login.success',
        'login.failed',
        'login.blocked',
        'login.replay',
        'logout',
        'session.rotated',
        'session.expired',
        'session.hijack_suspected',
        'role.changed',
        'admin.denied',
        'admin.granted',
        'totp.enrolled',
        'totp.failed',
        'csrf.failed',
        'rate.limited',
        'config.weak_key',
        'data.write',
    ];

    public static function record(string $event, array $context = []): void
    {
        if (!Config::secureBool('audit_enabled', true)) {
            return;
        }

        $path = self::path();
        $handle = @fopen($path, 'c+');
        if ($handle === false) {
            return;
        }

        try {
            if (!flock($handle, LOCK_EX)) {
                return;
            }

            $stat = fstat($handle);
            if ($stat !== false && (int) $stat['size'] > self::MAX_BYTES) {
                $rotated = $path . '.1';
                @unlink($rotated);
                @rename($path, $rotated);
                ftruncate($handle, 0);
                rewind($handle);
            }

            $previous = self::lastMac($handle);
            $payload = [
                'ts' => gmdate('c'),
                'event' => $event,
                'ip' => self::clientIp(),
                'uid' => self::currentUserId(),
                'sid' => self::sessionPrefix(),
                'ctx' => self::sanitise($context),
            ];
            $encoded = json_encode($payload, JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE) ?: '{}';
            $mac = Crypto::sign($previous . '|' . $encoded, 'audit');

            fseek($handle, 0, SEEK_END);
            fwrite($handle, json_encode([
                'p' => $payload,
                'prev' => $previous,
                'mac' => $mac,
            ], JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE) . "\n");
        } finally {
            flock($handle, LOCK_UN);
            fclose($handle);
        }

        // Mirror into the central log tree so an operator has one place to look
        // even before running verifyChain(). The chain file stays the source of
        // truth; this copy is for grepping and alerting.
        Logger::security($event, $context);
    }

    /**
     * Walk the chain and report the first record that does not verify.
     *
     * @return array{ok: bool, records: int, broken_at: ?int, reason: string}
     */
    public static function verifyChain(int $limit = 5000): array
    {
        $path = self::path();
        if (!is_file($path)) {
            return ['ok' => true, 'records' => 0, 'broken_at' => null, 'reason' => 'empty'];
        }

        $handle = @fopen($path, 'r');
        if ($handle === false) {
            return ['ok' => false, 'records' => 0, 'broken_at' => null, 'reason' => 'unreadable'];
        }

        $previous = '';
        $index = 0;
        try {
            while (($line = fgets($handle)) !== false && $index < $limit) {
                $index++;
                $line = trim($line);
                if ($line === '') {
                    continue;
                }
                $row = json_decode($line, true);
                if (!is_array($row) || !isset($row['p'], $row['prev'], $row['mac'])) {
                    return ['ok' => false, 'records' => $index - 1, 'broken_at' => $index, 'reason' => 'malformed'];
                }
                if ((string) $row['prev'] !== $previous) {
                    return ['ok' => false, 'records' => $index - 1, 'broken_at' => $index, 'reason' => 'chain_break'];
                }
                $encoded = json_encode($row['p'], JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE) ?: '{}';
                $expected = Crypto::sign($previous . '|' . $encoded, 'audit');
                if (!hash_equals($expected, (string) $row['mac'])) {
                    return ['ok' => false, 'records' => $index - 1, 'broken_at' => $index, 'reason' => 'bad_mac'];
                }
                $previous = (string) $row['mac'];
            }
        } finally {
            fclose($handle);
        }

        return ['ok' => true, 'records' => $index, 'broken_at' => null, 'reason' => 'verified'];
    }

    /** Most recent records, newest first (for the admin panel). */
    public static function recent(int $count = 50): array
    {
        $path = self::path();
        if (!is_file($path)) {
            return [];
        }
        $lines = @file($path, FILE_IGNORE_NEW_LINES | FILE_SKIP_EMPTY_LINES);
        if (!is_array($lines)) {
            return [];
        }
        $rows = [];
        foreach (array_reverse(array_slice($lines, -max(1, $count))) as $line) {
            $row = json_decode($line, true);
            if (is_array($row) && isset($row['p'])) {
                $rows[] = $row['p'];
            }
        }

        return $rows;
    }

    private static function path(): string
    {
        // The chain file lives inside the security channel so *every* log the app
        // writes sits under one root with a per-source subdirectory.
        $dir = Logger::channelDir('security');
        $path = $dir . '/audit-chain.log';
        if (!is_file($path)) {
            @touch($path);
            @chmod($path, 0600);
        }

        return $path;
    }

    private static function lastMac($handle): string
    {
        $stat = fstat($handle);
        $size = $stat === false ? 0 : (int) $stat['size'];
        if ($size <= 0) {
            return '';
        }

        $read = min($size, 65536);
        fseek($handle, -$read, SEEK_END);
        $tail = (string) fread($handle, $read);
        $lines = array_values(array_filter(explode("\n", $tail), static fn (string $l): bool => trim($l) !== ''));
        if ($lines === []) {
            return '';
        }
        $last = json_decode(trim((string) end($lines)), true);

        return is_array($last) && isset($last['mac']) ? (string) $last['mac'] : '';
    }

    private static function clientIp(): string
    {
        $ip = (string) ($_SERVER['REMOTE_ADDR'] ?? '');
        if ($ip === '' || filter_var($ip, FILTER_VALIDATE_IP) === false) {
            return 'unknown';
        }
        // Truncate IPv4 to /24 and IPv6 to /48: enough for forensics, less PII.
        if (str_contains($ip, ':')) {
            $parts = explode(':', $ip);

            return implode(':', array_slice($parts, 0, 3)) . '::';
        }
        $parts = explode('.', $ip);

        return implode('.', array_slice($parts, 0, 3)) . '.0';
    }

    private static function currentUserId(): ?int
    {
        $user = $_SESSION['kb_user'] ?? null;
        if (is_array($user) && isset($user['id'])) {
            return (int) $user['id'];
        }

        return null;
    }

    private static function sessionPrefix(): ?string
    {
        $sid = session_id();

        return $sid === '' ? null : substr(hash('sha256', $sid), 0, 12);
    }

    /** Drop anything that looks like a credential before it reaches disk. */
    private static function sanitise(array $context): array
    {
        $blocked = ['initdata', 'init_data', 'token', 'bot_token', 'password', 'secret',
                    'hash', 'authorization', 'cookie', 'totp', 'csrf', 'app_key'];
        $clean = [];
        foreach ($context as $key => $value) {
            $lower = strtolower((string) $key);
            foreach ($blocked as $needle) {
                if (str_contains($lower, $needle)) {
                    $clean[$key] = '[redacted]';
                    continue 2;
                }
            }
            if (is_array($value)) {
                $clean[$key] = self::sanitise($value);
            } elseif (is_bool($value) || is_int($value) || is_float($value) || $value === null) {
                $clean[$key] = $value;
            } else {
                $string = (string) $value;
                $clean[$key] = strlen($string) > 200 ? substr($string, 0, 200) . '…' : $string;
            }
        }

        return $clean;
    }
}

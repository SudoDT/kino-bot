<?php

declare(strict_types=1);

namespace KinoBot\Core;

/**
 * Single logging entry point for the whole application.
 *
 * Layout (everything the app writes lives under one root):
 *
 *   storage/logs/
 *     app/           application + business events      (app-YYYY-MM-DD.log)
 *     http/          request/response access trail      (access-YYYY-MM-DD.log)
 *     auth/          login, session, CSRF, 2FA          (auth-YYYY-MM-DD.log)
 *     security/      audit chain mirror + alerts        (security-YYYY-MM-DD.log)
 *     error/         PHP errors, exceptions, fatals      (error-YYYY-MM-DD.log)
 *     db/            slow/failed queries                 (db-YYYY-MM-DD.log)
 *     telegram/      initData rejections, bot API issues (telegram-YYYY-MM-DD.log)
 *     admin/         write operations by operators       (admin-YYYY-MM-DD.log)
 *     cron/          maintenance job runs                (cron-YYYY-MM-DD.log)
 *     system/        rotation + health snapshots         (system-YYYY-MM-DD.log)
 *
 * Why one place: support asks one question ("send me the logs"), retention is
 * one policy, and the directory is already denied to the web by storage/.htaccess.
 *
 * Each channel is a JSON-lines file so it can be parsed with jq/grep without a
 * schema, and each write is guarded by flock so concurrent requests interleave
 * at line level, never mid-line. Rotation happens on write, is size-based, and
 * keeps N generations; nothing depends on cron being available.
 */
final class Logger
{
    /** Channel => filename prefix. Keep in sync with the docblock above. */
    public const CHANNELS = [
        'app' => 'app',
        'http' => 'access',
        'auth' => 'auth',
        'security' => 'security',
        'error' => 'error',
        'db' => 'db',
        'telegram' => 'telegram',
        'admin' => 'admin',
        'cron' => 'cron',
        'system' => 'system',
    ];

    public const LEVELS = ['debug' => 10, 'info' => 20, 'notice' => 30, 'warning' => 40, 'error' => 50, 'critical' => 60];

    /** Rotate a channel when the active file passes this size. */
    private static int $maxBytes = 5_242_880;   // 5 MB

    /** How many rotated generations to keep per channel. */
    private static int $keep = 5;

    private static string $requestId = '';

    /**
     * Root directory for every log. One call site, one answer.
     */
    public static function root(): string
    {
        $configured = (string) Config::get('log_dir', '');
        $base = $configured !== '' ? $configured : Config::root() . '/storage/logs';

        return rtrim($base, '/\\');
    }

    /** Correlates every line written during one request. */
    public static function requestId(): string
    {
        if (self::$requestId === '') {
            self::$requestId = substr(bin2hex(random_bytes(8)), 0, 16);
        }

        return self::$requestId;
    }

    /** Ensure the channel directory exists and is not web-reachable. */
    public static function channelDir(string $channel): string
    {
        $dir = self::root() . '/' . $channel;
        if (!is_dir($dir)) {
            @mkdir($dir, 0750, true);
        }
        // A .htaccess per channel keeps the guard even if storage/ is moved.
        $guard = $dir . '/.htaccess';
        if (!is_file($guard)) {
            @file_put_contents($guard, "Require all denied\n");
            @chmod($guard, 0640);
        }

        return $dir;
    }

    /** Absolute path of the file a record will be appended to. */
    public static function path(string $channel, ?string $date = null): string
    {
        $prefix = self::CHANNELS[$channel] ?? 'app';
        $date = $date ?? gmdate('Y-m-d');

        return self::channelDir($channel) . '/' . $prefix . '-' . $date . '.log';
    }

    public static function debug(string $channel, string $message, array $context = []): void
    {
        self::log($channel, 'debug', $message, $context);
    }

    public static function info(string $channel, string $message, array $context = []): void
    {
        self::log($channel, 'info', $message, $context);
    }

    public static function warning(string $channel, string $message, array $context = []): void
    {
        self::log($channel, 'warning', $message, $context);
    }

    public static function error(string $channel, string $message, array $context = []): void
    {
        self::log($channel, 'error', $message, $context);
    }

    public static function critical(string $channel, string $message, array $context = []): void
    {
        self::log($channel, 'critical', $message, $context);
    }

    /**
     * Append one JSON line.
     *
     * Never throws: logging must not be able to take the app down. Failures fall
     * back to PHP's error_log so a broken disk still leaves a trace somewhere.
     */
    public static function log(string $channel, string $level, string $message, array $context = []): void
    {
        if (!self::enabled($level)) {
            return;
        }

        $channel = isset(self::CHANNELS[$channel]) ? $channel : 'app';
        $level = isset(self::LEVELS[$level]) ? $level : 'info';

        $record = [
            'ts' => gmdate('c'),
            'level' => $level,
            'channel' => $channel,
            'rid' => self::requestId(),
            'msg' => $message,
            'ctx' => self::sanitise($context),
        ];

        // Identity is attached once here so every line is attributable without
        // the caller repeating it (and without ever storing the session id).
        $user = $_SESSION['kb_user'] ?? null;
        if (is_array($user) && isset($user['id'])) {
            $record['uid'] = (int) $user['id'];
            $record['role'] = (string) ($user['role'] ?? 'user');
        }
        $record['ip'] = self::clientIp();
        $record['method'] = $_SERVER['REQUEST_METHOD'] ?? null;
        $record['uri'] = self::safeUri();

        $line = json_encode($record, JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE);
        if ($line === false) {
            return;
        }

        $path = self::path($channel);

        $handle = @fopen($path, 'ab');
        if ($handle === false) {
            // Last resort: the panel surfaces PHP's error log even when storage is full.
            @error_log('[kinobot:' . $channel . '] ' . $message . ' ' . json_encode($record['ctx']));
            return;
        }

        try {
            if (flock($handle, LOCK_EX)) {
                fwrite($handle, $line . "\n");
                flock($handle, LOCK_UN);
            }
        } finally {
            fclose($handle);
        }

        @chmod($path, 0640);
        self::rotateIfNeeded($channel, $path);

        if (self::LEVELS[$level] >= self::LEVELS['critical']) {
            @error_log('[kinobot] ' . $level . ' ' . $message);
        }
    }

    /** Convenience: record a completed HTTP request. */
    public static function request(int $status, float $startedAt, array $extra = []): void
    {
        if (!Config::secureBool('log_requests', true)) {
            return;
        }

        self::log('http', $status >= 500 ? 'error' : 'info', 'request', $extra + [
            'status' => $status,
            'ms' => (int) round((microtime(true) - $startedAt) * 1000),
            'bytes' => (int) ($_SERVER['CONTENT_LENGTH'] ?? 0),
            'referer' => self::truncate((string) ($_SERVER['HTTP_REFERER'] ?? ''), 200),
        ]);
    }

    /** Mirror a security audit event into its own channel. */
    public static function security(string $event, array $context = []): void
    {
        $level = 'info';
        foreach (['failed', 'denied', 'replay', 'hijack', 'blocked'] as $needle) {
            if (str_contains($event, $needle)) {
                $level = 'warning';
                break;
            }
        }

        self::log('security', $level, $event, $context);
    }

    /**
     * Per-channel listing with sizes and the active filename.
     * Powers the admin log viewer and the /health snapshot.
     *
     * @return array<string, array{dir: string, active: string, files: array<int, array{name: string, bytes: int, mtime: int}>}>
     */
    public static function inventory(): array
    {
        $out = [];
        foreach (array_keys(self::CHANNELS) as $channel) {
            $dir = self::root() . '/' . $channel;
            $files = [];
            foreach (glob($dir . '/*.log') ?: [] as $file) {
                $files[] = [
                    'name' => basename($file),
                    'bytes' => (int) @filesize($file),
                    'mtime' => (int) @filemtime($file),
                ];
            }
            usort($files, static fn (array $a, array $b): int => $b['mtime'] <=> $a['mtime']);
            $out[$channel] = [
                'dir' => $dir,
                'active' => basename(self::path($channel)),
                'files' => $files,
            ];
        }

        return $out;
    }

    /** Total bytes used by all channels (drives the admin warning banner). */
    public static function totalBytes(): int
    {
        $total = 0;
        foreach (array_keys(self::CHANNELS) as $channel) {
            foreach (glob(self::root() . '/' . $channel . '/*.log') ?: [] as $file) {
                $total += (int) @filesize($file);
            }
        }

        return $total;
    }

    /** Read the tail of a channel's active file (admin viewer). */
    public static function tail(string $channel, int $lines = 100): array
    {
        $channel = isset(self::CHANNELS[$channel]) ? $channel : 'app';
        $path = self::path($channel);
        if (!is_file($path)) {
            return [];
        }

        $handle = @fopen($path, 'r');
        if ($handle === false) {
            return [];
        }

        try {
            // Small files: read everything. Large files: seek back a window.
            if ((int) @filesize($path) > 262_144) {
                fseek($handle, -262_144, SEEK_END);
            }
            $rows = [];
            while (($line = fgets($handle)) !== false) {
                $decoded = json_decode(trim($line), true);
                if (is_array($decoded)) {
                    $rows[] = $decoded;
                }
            }

            return array_slice($rows, -max(1, $lines));
        } finally {
            fclose($handle);
        }
    }

    private static function enabled(string $level): bool
    {
        if (!Config::secureBool('log_enabled', true)) {
            return false;
        }

        $minimum = strtolower((string) Config::get('log_level', 'info'));
        $minimumRank = self::LEVELS[$minimum] ?? self::LEVELS['info'];

        return (self::LEVELS[$level] ?? 20) >= $minimumRank;
    }

    /** Size-based rotation with N generations; runs inline, needs no cron. */
    private static function rotateIfNeeded(string $channel, string $path): void
    {
        $size = (int) @filesize($path);
        if ($size < self::$maxBytes) {
            return;
        }

        // app-2026-11-14.log -> app-2026-11-14.1.log ... .N.log
        for ($index = self::$keep - 1; $index >= 1; $index--) {
            $older = preg_replace('/\.log$/', '.' . $index . '.log', $path);
            $newer = preg_replace('/\.log$/', '.' . ($index + 1) . '.log', $path);
            if (is_string($older) && is_string($newer) && is_file($older)) {
                @rename($older, $newer);
            }
        }

        $rolled = preg_replace('/\.log$/', '.1.log', $path);
        if (is_string($rolled)) {
            @rename($path, $rolled);
        }
        self::log('system', 'notice', 'log rotated', ['channel' => $channel, 'was_bytes' => $size]);
    }

    /** Request path without the query string: no tokens leak into logs. */
    private static function safeUri(): ?string
    {
        $uri = (string) ($_SERVER['REQUEST_URI'] ?? '');
        if ($uri === '') {
            return null;
        }
        $path = parse_url($uri, PHP_URL_PATH);

        return self::truncate(is_string($path) ? $path : '/', 200);
    }

    private static function clientIp(): string
    {
        $ip = (string) ($_SERVER['REMOTE_ADDR'] ?? '');
        if ($ip === '' || filter_var($ip, FILTER_VALIDATE_IP) === false) {
            return 'unknown';
        }
        // Store a network prefix, not the full address: enough to investigate,
        // less personal data at rest.
        if (str_contains($ip, ':')) {
            return implode(':', array_slice(explode(':', $ip), 0, 3)) . '::';
        }

        return implode('.', array_slice(explode('.', $ip), 0, 3)) . '.0';
    }

    private static function truncate(string $value, int $max): string
    {
        return strlen($value) <= $max ? $value : substr($value, 0, $max) . '...';
    }

    /** Redact credentials and cap value sizes before anything hits disk. */
    private static function sanitise(array $context): array
    {
        $blocked = ['initdata', 'init_data', 'token', 'password', 'secret', 'hash',
                    'authorization', 'cookie', 'csrf', 'app_key', 'signature'];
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
                $clean[$key] = self::truncate((string) $value, 300);
            }
        }

        return $clean;
    }
}

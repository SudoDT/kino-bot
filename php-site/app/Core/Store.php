<?php

declare(strict_types=1);

namespace KinoBot\Core;

/**
 * Small persisted key/value store backed by JSON files under storage/.
 *
 * Shared hosting has no Redis and we cannot depend on MySQL being provisioned,
 * so auth state (rate limits, replay cache, sessions, audit trail) lives in
 * files. Every write is serialised with an exclusive flock and the write itself
 * is atomic (temp file + rename), so two concurrent requests can never corrupt
 * or interleave each other's updates.
 */
final class Store
{
    private static bool $warned = false;

    public static function dir(string $bucket = ''): string
    {
        $base = Config::root() . '/storage';
        if (!is_dir($base)) {
            @mkdir($base, 0750, true);
        }
        $path = $bucket === '' ? $base : $base . '/' . $bucket;
        if (!is_dir($path)) {
            @mkdir($path, 0750, true);
        }

        return $path;
    }

    private static function file(string $bucket, string $key): string
    {
        // Keys are hashed: no traversal, no case-insensitive filename collisions.
        return self::dir($bucket) . '/' . hash('sha256', $key) . '.json';
    }

    public static function available(): bool
    {
        $dir = self::dir();
        if (!is_writable($dir) && !self::$warned) {
            self::$warned = true;
            Logger::log('error', 'warning', 'storage not writable', ['dir' => $dir]);
        }

        return is_writable($dir);
    }

    public static function get(string $bucket, string $key, mixed $default = null): mixed
    {
        $path = self::file($bucket, $key);
        if (!is_file($path)) {
            return $default;
        }
        $raw = @file_get_contents($path);
        if ($raw === false || $raw === '') {
            return $default;
        }
        $data = json_decode($raw, true);

        return is_array($data) ? $data : $default;
    }

    public static function put(string $bucket, string $key, array $value, ?int $ttl = null): bool
    {
        if (!self::available()) {
            return false;
        }

        if ($ttl !== null) {
            $value['_expires_at'] = time() + $ttl;
        }

        $path = self::file($bucket, $key);
        $tmp = $path . '.' . bin2hex(random_bytes(6)) . '.tmp';
        $json = json_encode($value, JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE);
        if ($json === false) {
            return false;
        }

        if (@file_put_contents($tmp, $json, LOCK_EX) === false) {
            return false;
        }
        @chmod($tmp, 0640);
        if (!@rename($tmp, $path)) {
            @unlink($tmp);
            return false;
        }

        return true;
    }

    public static function forget(string $bucket, string $key): void
    {
        @unlink(self::file($bucket, $key));
    }

    /** Read-modify-write under an exclusive lock. */
    public static function mutate(string $bucket, string $key, callable $mutator, ?int $ttl = null): mixed
    {
        if (!self::available()) {
            return null;
        }

        $path = self::file($bucket, $key);
        $lockPath = $path . '.lock';
        $handle = @fopen($lockPath, 'c');
        if ($handle === false) {
            return null;
        }

        try {
            if (!flock($handle, LOCK_EX)) {
                return null;
            }

            $current = null;
            if (is_file($path)) {
                $raw = @file_get_contents($path);
                $decoded = is_string($raw) && $raw !== '' ? json_decode($raw, true) : null;
                $current = is_array($decoded) ? $decoded : null;
            }

            // Honour an expired document at read time as well.
            if ($current !== null && isset($current['_expires_at']) && (int) $current['_expires_at'] < time()) {
                $current = null;
            }

            $next = $mutator($current);

            if ($next === null) {
                @unlink($path);
                return null;
            }

            if (!is_array($next)) {
                return $current;
            }

            if ($ttl !== null) {
                $next['_expires_at'] = time() + $ttl;
            }

            $json = json_encode($next, JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE);
            if ($json === false) {
                return $current;
            }
            $tmp = $path . '.' . bin2hex(random_bytes(6)) . '.tmp';
            if (@file_put_contents($tmp, $json, LOCK_EX) === false) {
                return $current;
            }
            @chmod($tmp, 0640);
            if (!@rename($tmp, $path)) {
                @unlink($tmp);
                return $current;
            }

            return $next;
        } finally {
            flock($handle, LOCK_UN);
            fclose($handle);
        }
    }

    /** Delete expired documents (called opportunistically, never blocks a request). */
    public static function gc(string $bucket, int $limit = 50): int
    {
        $dir = self::dir($bucket);
        $removed = 0;
        $handle = @opendir($dir);
        if ($handle === false) {
            return 0;
        }
        $now = time();
        try {
            while (($entry = readdir($handle)) !== false && $removed < $limit) {
                if ($entry === '.' || $entry === '..' || !str_ends_with($entry, '.json')) {
                    continue;
                }
                $path = $dir . '/' . $entry;
                $raw = @file_get_contents($path);
                if ($raw === false) {
                    continue;
                }
                $data = json_decode($raw, true);
                if (is_array($data) && isset($data['_expires_at']) && (int) $data['_expires_at'] < $now) {
                    @unlink($path);
                    $removed++;
                }
            }
        } finally {
            closedir($handle);
        }

        return $removed;
    }
}

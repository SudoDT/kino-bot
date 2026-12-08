<?php

declare(strict_types=1);

namespace KinoBot\Core;

/**
 * Sliding-window rate limiter with exponential lockout.
 *
 * Two counters are kept per subject: short (burst) and long (sustained). When a
 * subject keeps failing, `penalty()` escalates the lockout: 1s, 2s, 4s ... up to
 * a configured ceiling. State is per (bucket, subject) in the file store, so a
 * restart does not hand an attacker a clean slate.
 */
final class RateLimit
{
    public const BUCKET_INITDATA = 'auth.initdata';
    public const BUCKET_ADMIN = 'auth.admin';
    public const BUCKET_CSRF = 'auth.csrf';
    public const BUCKET_API = 'api';

    /**
     * @return array{allowed: bool, retry_after: int, remaining: int, reset_at: int}
     */
    public static function hit(string $bucket, string $subject, int $limit, int $windowSeconds): array
    {
        $key = $bucket . '|' . $subject;
        $now = time();

        $state = Store::mutate('ratelimit', $key, static function (?array $current) use ($now, $windowSeconds): array {
            $hits = [];
            foreach ((array) ($current['hits'] ?? []) as $ts) {
                $ts = (int) $ts;
                if ($ts > $now - $windowSeconds) {
                    $hits[] = $ts;
                }
            }
            $hits[] = $now;

            return ['hits' => $hits, 'updated_at' => $now];
        }, max($windowSeconds * 2, 120));

        $hits = is_array($state) ? (array) ($state['hits'] ?? []) : [];
        $count = count($hits);
        $oldest = $hits === [] ? $now : (int) min($hits);
        $resetAt = $oldest + $windowSeconds;

        return [
            'allowed' => $count <= $limit,
            'retry_after' => max(0, $resetAt - $now),
            'remaining' => max(0, $limit - $count),
            'reset_at' => $resetAt,
        ];
    }

    /** Count a failure and return the lockout duration in seconds (0 = none). */
    public static function penalty(string $bucket, string $subject, int $baseSeconds = 1, int $maxSeconds = 900): int
    {
        $key = 'penalty|' . $bucket . '|' . $subject;
        $now = time();

        $state = Store::mutate('ratelimit', $key, static function (?array $current) use ($now): array {
            if ($current !== null && isset($current['until']) && (int) $current['until'] > $now) {
                // Still locked out: escalate.
                $strikes = (int) ($current['strikes'] ?? 1) + 1;
            } else {
                $strikes = (int) ($current['strikes'] ?? 0) + 1;
            }

            return ['strikes' => $strikes, 'updated_at' => $now];
        }, $maxSeconds * 2);

        if (!is_array($state)) {
            return 0;
        }

        $strikes = max(1, (int) ($state['strikes'] ?? 1));
        // 1, 2, 4, 8 ... capped; strike 1 produces no delay so honest typos are free.
        if ($strikes <= 1) {
            return 0;
        }

        $delay = (int) min($maxSeconds, $baseSeconds * (2 ** ($strikes - 2)));
        Store::put('locking', $key, ['until' => $now + $delay, 'strikes' => $strikes], $maxSeconds * 2);

        return $delay;
    }

    /** Seconds remaining on an active lockout, 0 when free. */
    public static function lockedFor(string $bucket, string $subject): int
    {
        $key = 'penalty|' . $bucket . '|' . $subject;
        $state = Store::get('locking', $key);
        if (!is_array($state) || !isset($state['until'])) {
            return 0;
        }

        return max(0, (int) $state['until'] - time());
    }

    /** Clear the penalty counter after a success. */
    public static function clear(string $bucket, string $subject): void
    {
        $key = 'penalty|' . $bucket . '|' . $subject;
        Store::forget('locking', $key);
        Store::forget('ratelimit', 'penalty|' . $bucket . '|' . $subject);
    }

    /**
     * Best-effort client identity for pre-login throttling.
     *
     * The shared host sits behind a proxy, so X-Forwarded-For is only believed
     * when `trust_proxy` is on. Even then only the last hop is used, because the
     * client controls the earlier entries.
     */
    public static function clientKey(): string
    {
        $ip = (string) ($_SERVER['REMOTE_ADDR'] ?? '0.0.0.0');
        if (Config::secureBool('trust_proxy', false)) {
            $forwarded = (string) ($_SERVER['HTTP_X_FORWARDED_FOR'] ?? '');
            if ($forwarded !== '') {
                $parts = array_values(array_filter(array_map('trim', explode(',', $forwarded))));
                $candidate = end($parts) ?: '';
                if ($candidate !== '' && filter_var($candidate, FILTER_VALIDATE_IP) !== false) {
                    $ip = $candidate;
                }
            }
        }

        // A coarse bucket keeps the filesystem from exploding on IPv6 churn.
        return hash('sha256', $ip . '|' . (string) ($_SERVER['HTTP_USER_AGENT'] ?? ''));
    }
}

<?php

declare(strict_types=1);

namespace KinoBot\Core;

/**
 * Authentication orchestrator.
 *
 * Login happens in exactly one place: a Telegram `initData` payload whose HMAC
 * is verified against the bot token. Everything else here is a guard built on
 * top of that verified identity:
 *
 *   initData -> verify HMAC -> replay guard -> rate limit -> hardened session
 *
 * The session is enforced by SessionGuard (fingerprint, timeouts, epoch, signed
 * payload) and authorisation is delegated to Rbac, so a role can never be
 * inferred from client input.
 */
final class Auth
{
    private const INITDATA_MAX_AGE = 3600;
    private const REPLAY_TTL = 3600;

    private static ?array $cachedUser = null;

    private static bool $resolved = false;

    public static function boot(): void
    {
        SessionGuard::boot();

        if (!Crypto::hasStrongKey()) {
            $marker = 'weak_key_' . gmdate('YmdH');
            if (Store::get('flags', $marker) === null) {
                Store::put('flags', $marker, ['at' => time()], 7200);
                AuditLog::record('config.weak_key', [
                    'note' => 'app_key missing or shorter than 32 chars; derived fallback in use',
                ]);
            }
        }
    }

    public static function isHttps(): bool
    {
        return SessionGuard::isHttps();
    }

    public static function csrf(): string
    {
        return Csrf::token('default');
    }

    public static function csrfFor(string $scope): string
    {
        return Csrf::token($scope);
    }

    public static function checkCsrf(?string $token, string $scope = 'default'): bool
    {
        if (Csrf::validate($token, $scope)) {
            return true;
        }

        AuditLog::record('csrf.failed', ['scope' => $scope]);
        $delay = RateLimit::penalty(RateLimit::BUCKET_CSRF, RateLimit::clientKey(), 2, 300);
        if ($delay > 0) {
            AuditLog::record('rate.limited', ['bucket' => 'csrf', 'delay' => $delay]);
        }

        return false;
    }

    /**
     * Authenticate a Telegram initData payload.
     *
     * @return array{ok: bool, user: ?array, reason: string, retry_after: int}
     */
    public static function loginWithInitData(string $initData, string $surface = 'webapp'): array
    {
        $clientKey = RateLimit::clientKey();

        $lock = RateLimit::lockedFor(RateLimit::BUCKET_INITDATA, $clientKey);
        if ($lock > 0) {
            AuditLog::record('login.blocked', ['reason' => 'lockout', 'retry_after' => $lock, 'surface' => $surface]);
            return ['ok' => false, 'user' => null, 'reason' => 'locked_out', 'retry_after' => $lock];
        }

        $limit = RateLimit::hit(RateLimit::BUCKET_INITDATA, $clientKey, 30, 300);
        if (!$limit['allowed']) {
            AuditLog::record('rate.limited', ['bucket' => 'initdata', 'retry_after' => $limit['retry_after']]);
            return ['ok' => false, 'user' => null, 'reason' => 'rate_limited', 'retry_after' => $limit['retry_after']];
        }

        $result = Telegram::validateInitData(
            $initData,
            Config::secret('bot_token'),
            self::INITDATA_MAX_AGE
        );

        if (!$result['ok'] || $result['user'] === null) {
            $delay = RateLimit::penalty(RateLimit::BUCKET_INITDATA, $clientKey, 1, 900);
            AuditLog::record('login.failed', [
                'reason' => $result['reason'],
                'surface' => $surface,
                'penalty' => $delay,
            ]);
            Logger::log('telegram', 'warning', 'initData rejected', [
                'reason' => $result['reason'],
                'surface' => $surface,
                'penalty' => $delay,
            ]);
            return ['ok' => false, 'user' => null, 'reason' => $result['reason'], 'retry_after' => $delay];
        }

        $telegramUser = $result['user'];
        $telegramId = (int) $telegramUser['id'];

        // Replay guard: one initData payload authenticates exactly one session.
        $replayKey = hash('sha256', (string) ($result['data']['hash'] ?? '') . '|' . $telegramId);
        if (Store::get('replay', $replayKey) !== null) {
            AuditLog::record('login.replay', ['uid' => $telegramId, 'surface' => $surface]);
            return ['ok' => false, 'user' => null, 'reason' => 'replayed_init_data', 'retry_after' => 30];
        }

        if (self::isBanned($telegramId)) {
            AuditLog::record('login.blocked', ['reason' => 'banned', 'uid' => $telegramId]);
            return ['ok' => false, 'user' => null, 'reason' => 'banned', 'retry_after' => 0];
        }

        Store::put('replay', $replayKey, ['uid' => $telegramId, 'at' => time()], self::REPLAY_TTL);
        RateLimit::clear(RateLimit::BUCKET_INITDATA, $clientKey);

        $role = Rbac::resolveRole($telegramId);
        $identity = self::buildIdentity($telegramUser, $role);
        SessionGuard::attach($identity);
        self::rememberUser($telegramId, $telegramUser);

        AuditLog::record('login.success', [
            'uid' => $telegramId,
            'role' => $role,
            'surface' => $surface,
            'admin' => Rbac::atLeast($role, Rbac::ADMIN),
        ]);
        Logger::log('auth', 'info', 'login succeeded', [
            'uid' => $telegramId,
            'role' => $role,
            'surface' => $surface,
        ]);

        self::$cachedUser = $identity;
        self::$resolved = true;

        return ['ok' => true, 'user' => $identity, 'reason' => 'ok', 'retry_after' => 0];
    }

    public static function logout(string $reason = 'user'): void
    {
        $user = self::user();
        if ($user !== null) {
            AuditLog::record('logout', ['reason' => $reason, 'uid' => (int) $user['id']]);
            Logger::log('auth', 'info', 'logout', ['reason' => $reason, 'uid' => (int) $user['id']]);
        }
        SessionGuard::detach(true);
        self::$cachedUser = null;
        self::$resolved = false;
    }

    public static function user(): ?array
    {
        if (self::$resolved) {
            return self::$cachedUser;
        }
        self::$resolved = true;
        self::$cachedUser = SessionGuard::refreshRole();

        return self::$cachedUser;
    }

    public static function id(): ?int
    {
        $user = self::user();

        return $user === null ? null : (int) $user['id'];
    }

    public static function check(): bool
    {
        return self::user() !== null;
    }

    public static function role(): string
    {
        $user = self::user();

        return $user === null ? Rbac::GUEST : (string) ($user['role'] ?? Rbac::USER);
    }

    public static function can(string $capability): bool
    {
        return Rbac::can(self::role(), $capability);
    }

    public static function isAdmin(): bool
    {
        return Rbac::atLeast(self::role(), Rbac::ADMIN);
    }

    public static function isOwner(): bool
    {
        return self::role() === Rbac::OWNER;
    }

    /** Uniform 404 for anonymous callers: no endpoint oracle. */
    public static function requireUser(): array
    {
        $user = self::user();
        if ($user === null) {
            View::json(['detail' => 'Not Found'], 404);
            exit;
        }

        return $user;
    }

    public static function requireCapability(string $capability): array
    {
        $user = self::requireUser();
        if (!Rbac::can((string) ($user['role'] ?? ''), $capability)) {
            AuditLog::record('admin.denied', [
                'uid' => (int) $user['id'],
                'capability' => $capability,
                'role' => (string) ($user['role'] ?? ''),
            ]);
            View::json(['detail' => 'Not Found'], 404);
            exit;
        }

        return $user;
    }

    public static function requireAdmin(): array
    {
        return self::requireCapability('admin.access');
    }

    public static function isBanned(int $telegramId): bool
    {
        if ($telegramId <= 0) {
            return false;
        }
        $entry = Store::get('bans', (string) $telegramId);
        if (!is_array($entry)) {
            return false;
        }
        $until = (int) ($entry['until'] ?? 0);

        return $until === 0 || $until > time();
    }

    public static function ban(int $telegramId, string $reason = '', ?int $ttlSeconds = null): bool
    {
        if ($telegramId <= 0) {
            return false;
        }
        AuditLog::record('role.changed', ['uid' => $telegramId, 'action' => 'ban', 'ttl' => $ttlSeconds]);

        return Store::put('bans', (string) $telegramId, [
            'reason' => substr($reason, 0, 200),
            'until' => $ttlSeconds === null ? 0 : time() + $ttlSeconds,
            'at' => time(),
        ], $ttlSeconds === null ? null : $ttlSeconds + 60);
    }

    public static function unban(int $telegramId): void
    {
        AuditLog::record('role.changed', ['uid' => $telegramId, 'action' => 'unban']);
        Store::forget('bans', (string) $telegramId);
    }

    private static function buildIdentity(array $telegramUser, string $role): array
    {
        return [
            'id' => (int) $telegramUser['id'],
            'name' => Telegram::displayName($telegramUser),
            'username' => $telegramUser['username'] ?? null,
            'photo' => $telegramUser['photo_url'] ?? null,
            'lang' => $telegramUser['language_code'] ?? (string) Config::get('locale', 'uz'),
            'premium' => (bool) ($telegramUser['is_premium'] ?? false),
            'role' => $role,
            'admin' => Rbac::atLeast($role, Rbac::ADMIN),
            'at' => time(),
        ];
    }

    /** Tiny profile cache so the admin panel can list recent users. */
    private static function rememberUser(int $telegramId, array $telegramUser): void
    {
        Store::put('users', (string) $telegramId, [
            'id' => $telegramId,
            'name' => Telegram::displayName($telegramUser),
            'username' => $telegramUser['username'] ?? null,
            'lang' => $telegramUser['language_code'] ?? null,
            'last_seen' => time(),
            'role' => Rbac::resolveRole($telegramId),
        ]);
    }
}

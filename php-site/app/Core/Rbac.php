<?php

declare(strict_types=1);

namespace KinoBot\Core;

/**
 * Role-based access control.
 *
 * Roles are ordered: a higher rank implies every capability of the ranks below.
 * The role is derived on the server from immutable Telegram ids (ADMIN ids,
 * moderator ids, database row) — never from anything the client sends.
 */
final class Rbac
{
    public const GUEST = 'guest';
    public const USER = 'user';
    public const SUPPORTER = 'supporter';
    public const MODERATOR = 'moderator';
    public const ADMIN = 'admin';
    public const OWNER = 'owner';

    /** Ordered from weakest to strongest. */
    private const RANKS = [
        self::GUEST => 0,
        self::USER => 10,
        self::SUPPORTER => 20,
        self::MODERATOR => 30,
        self::ADMIN => 40,
        self::OWNER => 50,
    ];

    /** capability => minimum role */
    private const CAPABILITIES = [
        'catalog.view' => self::GUEST,
        'favorite.toggle' => self::USER,
        'profile.view' => self::USER,
        'profile.edit' => self::USER,
        'support.create' => self::USER,
        'content.preview' => self::SUPPORTER,
        'content.stream' => self::SUPPORTER,
        'content.create' => self::MODERATOR,
        'content.edit' => self::MODERATOR,
        'content.delete' => self::ADMIN,
        'user.list' => self::MODERATOR,
        'user.ban' => self::ADMIN,
        'user.role' => self::OWNER,
        'admin.access' => self::ADMIN,
        'audit.read' => self::ADMIN,
        'settings.write' => self::OWNER,
    ];

    public static function rank(string $role): int
    {
        return self::RANKS[$role] ?? 0;
    }

    public static function atLeast(string $role, string $required): bool
    {
        return self::rank($role) >= self::rank($required);
    }

    public static function can(string $role, string $capability): bool
    {
        $required = self::CAPABILITIES[$capability] ?? self::OWNER;

        return self::atLeast($role, $required);
    }

    /** @return array<int, string> */
    public static function roles(): array
    {
        return array_keys(self::RANKS);
    }

    /** @return array<string, string> */
    public static function capabilities(): array
    {
        return self::CAPABILITIES;
    }

    /**
     * Resolve the role for a Telegram id.
     *
     * Precedence: configured owner id > ADMIN_TELEGRAM_IDS > persisted role >
     * plain user. A persisted role can never exceed ADMIN unless the id is the
     * owner, and it can never be granted to an id the operator removed.
     */
    public static function resolveRole(int $telegramId): string
    {
        if ($telegramId <= 0) {
            return self::GUEST;
        }

        $ownerId = (int) Config::get('owner_telegram_id', 0);
        if ($ownerId > 0 && $telegramId === $ownerId) {
            return self::OWNER;
        }

        if (self::isConfiguredAdmin($telegramId)) {
            return self::ADMIN;
        }

        $moderators = self::idList(Config::get('moderator_telegram_ids', []));
        if (in_array($telegramId, $moderators, true)) {
            return self::MODERATOR;
        }

        $stored = Store::get('roles', (string) $telegramId);
        if (is_array($stored) && isset($stored['role']) && is_string($stored['role'])) {
            $role = $stored['role'];
            if (in_array($role, [self::SUPPORTER, self::MODERATOR], true)) {
                if (isset($stored['_expires_at']) && (int) $stored['_expires_at'] < time()) {
                    return self::USER;
                }

                return $role;
            }
        }

        return self::USER;
    }

    public static function isConfiguredAdmin(int $telegramId): bool
    {
        if (!Config::secureBool('admin_enabled', true)) {
            return false;
        }

        return in_array($telegramId, self::idList(Config::get('admin_telegram_ids', [])), true);
    }

    /** Grant a non-privileged role (supporter/moderator) with an optional TTL. */
    public static function grant(int $telegramId, string $role, ?int $ttlSeconds = null): bool
    {
        if ($telegramId <= 0 || !in_array($role, [self::SUPPORTER, self::MODERATOR], true)) {
            return false;
        }

        return Store::put(
            'roles',
            (string) $telegramId,
            ['role' => $role, 'granted_at' => time()],
            $ttlSeconds
        );
    }

    public static function revoke(int $telegramId): void
    {
        Store::forget('roles', (string) $telegramId);
    }

    /**
     * @param mixed $value list, CSV string or single id
     * @return array<int, int>
     */
    private static function idList(mixed $value): array
    {
        if (is_string($value)) {
            $value = array_filter(array_map('trim', explode(',', $value)), static fn ($v) => $v !== '');
        }
        if (!is_array($value)) {
            return [];
        }

        return array_values(array_filter(array_map('intval', $value), static fn (int $id): bool => $id > 0));
    }
}

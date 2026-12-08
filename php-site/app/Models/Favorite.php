<?php

declare(strict_types=1);

namespace KinoBot\Models;

use KinoBot\Core\Db;

/**
 * Favourites for a verified Telegram user.
 *
 * Uses a MySQL table when available; otherwise keeps the state in the PHP session
 * so the button still works end-to-end on a bare shared host.
 */
final class Favorite
{
    private const TABLE = 'php_favorites';

    private static function sessionKey(): string
    {
        return 'favorites';
    }

    /** @return array<int, int> */
    private static function fromSession(): array
    {
        $list = $_SESSION[self::sessionKey()] ?? [];
        return is_array($list) ? array_map('intval', $list) : [];
    }

    private static function toSession(array $ids): void
    {
        $_SESSION[self::sessionKey()] = array_values(array_unique(array_map('intval', $ids)));
    }

    public static function has(int $userId, int $movieId): bool
    {
        if (Db::isReady()) {
            $row = Db::first(
                'SELECT id FROM ' . self::TABLE . ' WHERE user_id = :u AND movie_id = :m LIMIT 1',
                [':u' => $userId, ':m' => $movieId]
            );
            return $row !== null;
        }
        return in_array($movieId, self::fromSession(), true);
    }

    /** @return bool true when the movie is now a favourite */
    public static function toggle(int $userId, int $movieId): bool
    {
        if (Db::isReady()) {
            if (self::has($userId, $movieId)) {
                Db::exec(
                    'DELETE FROM ' . self::TABLE . ' WHERE user_id = :u AND movie_id = :m',
                    [':u' => $userId, ':m' => $movieId]
                );
                return false;
            }
            Db::exec(
                'INSERT INTO ' . self::TABLE . ' (user_id, movie_id, created_at) VALUES (:u, :m, NOW())',
                [':u' => $userId, ':m' => $movieId]
            );
            return true;
        }

        $ids = self::fromSession();
        if (in_array($movieId, $ids, true)) {
            self::toSession(array_values(array_diff($ids, [$movieId])));
            return false;
        }
        $ids[] = $movieId;
        self::toSession($ids);
        return true;
    }

    /** @return array<int, int> */
    public static function listForUser(int $userId): array
    {
        if (Db::isReady()) {
            $rows = Db::all(
                'SELECT movie_id FROM ' . self::TABLE . ' WHERE user_id = :u ORDER BY created_at DESC',
                [':u' => $userId]
            );
            return array_map(static fn (array $r): int => (int) $r['movie_id'], $rows);
        }
        return self::fromSession();
    }
}

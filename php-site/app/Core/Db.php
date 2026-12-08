<?php

declare(strict_types=1);

namespace KinoBot\Core;

use PDO;
use PDOException;

/**
 * Thin PDO wrapper.
 *
 * Every query is parameterised — no string interpolation anywhere. When no DSN is
 * configured the app degrades to a read-only demo catalogue instead of crashing,
 * so the site is always browsable.
 */
final class Db
{
    private static ?PDO $pdo = null;

    private static bool $attempted = false;

    private static ?string $error = null;

    public static function pdo(): ?PDO
    {
        if (self::$attempted) {
            return self::$pdo;
        }
        self::$attempted = true;

        $dsn = (string) Config::get('db_dsn', '');
        if ($dsn === '') {
            self::$error = 'db_dsn is not configured';
            return null;
        }

        try {
            self::$pdo = new PDO(
                $dsn,
                (string) Config::get('db_user', ''),
                (string) Config::get('db_pass', ''),
                [
                    PDO::ATTR_ERRMODE => PDO::ERRMODE_EXCEPTION,
                    PDO::ATTR_DEFAULT_FETCH_MODE => PDO::FETCH_ASSOC,
                    PDO::ATTR_EMULATE_PREPARES => false,
                    PDO::ATTR_STRINGIFY_FETCHES => false,
                ]
            );
        } catch (PDOException $e) {
            self::$error = $e->getMessage();
            Logger::log('db', 'error', 'connect failed', ['err' => $e->getMessage()]);
            self::$pdo = null;
        }

        return self::$pdo;
    }

    public static function isReady(): bool
    {
        return self::pdo() instanceof PDO;
    }

    public static function error(): ?string
    {
        return self::$error;
    }

    /** Run a prepared statement and return all rows. */
    public static function all(string $sql, array $params = []): array
    {
        $pdo = self::pdo();
        if ($pdo === null) {
            return [];
        }
        try {
            $stmt = $pdo->prepare($sql);
            $stmt->execute($params);
            return $stmt->fetchAll();
        } catch (PDOException $e) {
            Logger::log('db', 'error', 'query failed', ['err' => $e->getMessage(), 'sql' => $sql]);
            return [];
        }
    }

    /** Run a prepared statement and return the first row (or null). */
    public static function first(string $sql, array $params = []): ?array
    {
        $rows = self::all($sql, $params);
        return $rows[0] ?? null;
    }

    /** Scalar helper (COUNT(*) etc.). */
    public static function scalar(string $sql, array $params = []): int
    {
        $pdo = self::pdo();
        if ($pdo === null) {
            return 0;
        }
        try {
            $stmt = $pdo->prepare($sql);
            $stmt->execute($params);
            return (int) $stmt->fetchColumn();
        } catch (PDOException $e) {
            Logger::log('db', 'error', 'scalar failed', ['err' => $e->getMessage(), 'sql' => $sql]);
            return 0;
        }
    }

    /** INSERT/UPDATE/DELETE; returns affected rows or false. */
    public static function exec(string $sql, array $params = []): int|false
    {
        $pdo = self::pdo();
        if ($pdo === null) {
            return false;
        }
        try {
            $stmt = $pdo->prepare($sql);
            $stmt->execute($params);
            return $stmt->rowCount();
        } catch (PDOException $e) {
            Logger::log('db', 'error', 'exec failed', ['err' => $e->getMessage(), 'sql' => $sql]);
            return false;
        }
    }

    public static function lastId(): int
    {
        $pdo = self::pdo();
        return $pdo === null ? 0 : (int) $pdo->lastInsertId();
    }
}

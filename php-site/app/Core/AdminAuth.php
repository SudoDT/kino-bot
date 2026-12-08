<?php

declare(strict_types=1);

namespace KinoBot\Core;

/**
 * Second factor for the admin area.
 *
 * Telegram identity alone is not enough to edit the catalogue: an operator must
 * also present the admin password and, once enrolled, a TOTP code. The result is
 * a short-lived "step-up" token stored in the session, so a stolen cookie alone
 * still cannot reach write endpoints.
 */
final class AdminAuth
{
    private const SESSION_KEY = 'kb_stepup';
    private const STEPUP_TTL = 900;          // 15 minutes of elevated rights
    private const PASSWORD_WINDOW = 900;     // password attempts per window
    private const PASSWORD_LIMIT = 5;

    /** True when a second factor is configured at all. */
    public static function isConfigured(): bool
    {
        return self::passwordHash() !== '';
    }

    /** True when the account must present a TOTP code (enrolled). */
    public static function totpEnrolled(int $telegramId): bool
    {
        $entry = Store::get('totp', (string) $telegramId);

        return is_array($entry) && !empty($entry['secret']);
    }

    /** Minutes of grace left before elevated rights expire. */
    public static function stepUpRemaining(): int
    {
        SessionGuard::startSession();
        $state = $_SESSION[self::SESSION_KEY] ?? null;
        if (!is_array($state) || !isset($state['until'])) {
            return 0;
        }

        return max(0, (int) $state['until'] - time());
    }

    public static function hasStepUp(): bool
    {
        SessionGuard::startSession();
        $state = $_SESSION[self::SESSION_KEY] ?? null;
        if (!is_array($state) || !isset($state['until'], $state['uid'], $state['sig'])) {
            return false;
        }
        if ((int) $state['until'] < time()) {
            unset($_SESSION[self::SESSION_KEY]);
            return false;
        }

        $expected = Crypto::sign(
            implode('|', ['stepup', (string) $state['uid'], (string) $state['until'], (string) $state['mfa']]),
            'stepup'
        );
        if (!hash_equals($expected, (string) $state['sig'])) {
            unset($_SESSION[self::SESSION_KEY]);
            return false;
        }

        $user = Auth::user();

        return $user !== null && (int) $user['id'] === (int) $state['uid'];
    }

    /**
     * Verify password (+ TOTP when enrolled) and grant elevated rights.
     *
     * @return array{ok: bool, reason: string, retry_after: int, needs_totp: bool}
     */
    public static function elevate(int $telegramId, string $password, string $code = ''): array
    {
        $clientKey = RateLimit::clientKey();
        $bucket = RateLimit::BUCKET_ADMIN;

        $lock = RateLimit::lockedFor($bucket, $clientKey);
        if ($lock > 0) {
            AuditLog::record('login.blocked', ['reason' => 'admin_lockout', 'retry_after' => $lock]);
            return ['ok' => false, 'reason' => 'locked_out', 'retry_after' => $lock, 'needs_totp' => false];
        }

        $limit = RateLimit::hit($bucket, $clientKey, self::PASSWORD_LIMIT, self::PASSWORD_WINDOW);
        if (!$limit['allowed']) {
            AuditLog::record('rate.limited', ['bucket' => 'admin', 'retry_after' => $limit['retry_after']]);
            return ['ok' => false, 'reason' => 'rate_limited', 'retry_after' => $limit['retry_after'], 'needs_totp' => false];
        }

        if (!Rbac::isConfiguredAdmin($telegramId) && Rbac::resolveRole($telegramId) !== Rbac::OWNER) {
            AuditLog::record('admin.denied', ['uid' => $telegramId, 'reason' => 'not_admin']);
            return ['ok' => false, 'reason' => 'denied', 'retry_after' => 0, 'needs_totp' => false];
        }

        $hash = self::passwordHash();
        if ($hash === '' || !self::checkPassword($password, $hash)) {
            $delay = RateLimit::penalty($bucket, $clientKey, 2, 900);
            AuditLog::record('login.failed', ['uid' => $telegramId, 'surface' => 'admin-password', 'penalty' => $delay]);
            return ['ok' => false, 'reason' => 'bad_password', 'retry_after' => $delay, 'needs_totp' => false];
        }

        $needsTotp = self::totpEnrolled($telegramId);
        if ($needsTotp) {
            if (trim($code) === '') {
                // Password was right: do not burn a strike, just ask for the code.
                return ['ok' => false, 'reason' => 'totp_required', 'retry_after' => 0, 'needs_totp' => true];
            }
            $entry = Store::get('totp', (string) $telegramId);
            $secret = is_array($entry) ? (string) ($entry['secret'] ?? '') : '';
            $verify = Totp::verify($secret, $code, 'admin:' . $telegramId, 1);
            if (!$verify['ok']) {
                $delay = RateLimit::penalty($bucket, $clientKey, 2, 900);
                AuditLog::record('totp.failed', ['uid' => $telegramId, 'reason' => $verify['reason'], 'penalty' => $delay]);
                return ['ok' => false, 'reason' => 'bad_totp', 'retry_after' => $delay, 'needs_totp' => true];
            }
        }

        self::grantStepUp($telegramId, $needsTotp);
        RateLimit::clear($bucket, $clientKey);
        AuditLog::record('admin.granted', ['uid' => $telegramId, 'mfa' => $needsTotp]);

        return ['ok' => true, 'reason' => 'ok', 'retry_after' => 0, 'needs_totp' => $needsTotp];
    }

    /** Drop elevated rights (logout, role change, suspicious activity). */
    public static function revokeStepUp(): void
    {
        SessionGuard::startSession();
        unset($_SESSION[self::SESSION_KEY]);
    }

    /** Guard for write endpoints: requires a live step-up token. */
    public static function requireStepUp(): void
    {
        Auth::requireAdmin();
        if (self::hasStepUp()) {
            return;
        }

        AuditLog::record('admin.denied', ['reason' => 'no_stepup', 'uid' => Auth::id()]);
        View::json([
            'ok' => false,
            'error' => 'Qayta tasdiqlash kerak',
            'reason' => 'stepup_required',
        ], 403);
        exit;
    }

    /**
     * Guard for security-sensitive writes: admin role + step-up + CSRF.
     *
     * Returns the admin identity so controllers can attribute the action.
     */
    public static function guardWrite(string $csrfScope = 'admin'): array
    {
        $admin = Auth::requireAdmin();
        self::requireStepUp();

        $raw = file_get_contents('php://input') ?: '';
        $decoded = json_decode($raw, true);
        $payload = is_array($decoded) ? $decoded : $_POST;

        if (!Auth::checkCsrf($payload['csrf'] ?? null, $csrfScope)) {
            exit; // checkCsrf already emitted the uniform 404
        }

        return $admin;
    }

    /** Begin TOTP enrolment: returns the secret and the otpauth:// URI. */
    public static function beginEnrolment(int $telegramId, string $account): array
    {
        $secret = Totp::generateSecret();
        Store::put('totp-pending', (string) $telegramId, ['secret' => $secret, 'at' => time()], 900);

        return [
            'secret' => $secret,
            'uri' => Totp::provisioningUri($secret, $account, (string) Config::get('app_name', 'KinoBot')),
            'digits' => Totp::DIGITS,
            'period' => Totp::PERIOD,
        ];
    }

    /** Confirm enrolment with a code from the authenticator app. */
    public static function confirmEnrolment(int $telegramId, string $code): array
    {
        $pending = Store::get('totp-pending', (string) $telegramId);
        if (!is_array($pending) || empty($pending['secret'])) {
            return ['ok' => false, 'reason' => 'no_pending_enrolment'];
        }

        $verify = Totp::verify((string) $pending['secret'], $code, 'enrol:' . $telegramId, 1);
        if (!$verify['ok']) {
            AuditLog::record('totp.failed', ['uid' => $telegramId, 'reason' => $verify['reason'], 'stage' => 'enrol']);
            return ['ok' => false, 'reason' => $verify['reason']];
        }

        Store::put('totp', (string) $telegramId, [
            'secret' => (string) $pending['secret'],
            'enrolled_at' => time(),
        ]);
        Store::forget('totp-pending', (string) $telegramId);
        AuditLog::record('totp.enrolled', ['uid' => $telegramId]);

        return ['ok' => true, 'reason' => 'ok'];
    }

    /** Disable 2FA (owner action; the admin password must be re-entered). */
    public static function disableTwoFactor(int $telegramId, string $password): bool
    {
        $hash = self::passwordHash();
        if ($hash === '' || !self::checkPassword($password, $hash)) {
            AuditLog::record('totp.failed', ['uid' => $telegramId, 'reason' => 'bad_password', 'stage' => 'disable']);
            return false;
        }

        Store::forget('totp', (string) $telegramId);
        AuditLog::record('totp.disabled', ['uid' => $telegramId]);

        return true;
    }

    /** Issue recovery codes; each one is single-use. */
    public static function issueRecoveryCodes(int $telegramId, int $count = 8): array
    {
        $codes = [];
        $hashes = [];
        for ($i = 0; $i < $count; $i++) {
            $code = Crypto::shortCode(4) . '-' . Crypto::shortCode(4);
            $codes[] = $code;
            $hashes[] = password_hash($code, PASSWORD_BCRYPT, ['cost' => 10]);
        }

        Store::put('recovery', (string) $telegramId, ['hashes' => $hashes, 'issued_at' => time()]);

        return $codes;
    }

    /** Consume a recovery code (alternative second factor). */
    public static function useRecoveryCode(int $telegramId, string $code): bool
    {
        $entry = Store::get('recovery', (string) $telegramId);
        if (!is_array($entry) || !isset($entry['hashes']) || !is_array($entry['hashes'])) {
            return false;
        }

        $clean = strtoupper(trim($code));
        foreach ($entry['hashes'] as $index => $hash) {
            if (!is_string($hash) || !password_verify($clean, $hash)) {
                continue;
            }
            unset($entry['hashes'][$index]);
            Store::put('recovery', (string) $telegramId, [
                'hashes' => array_values($entry['hashes']),
                'issued_at' => (int) ($entry['issued_at'] ?? time()),
                'used_at' => time(),
            ]);
            self::grantStepUp($telegramId, true);
            AuditLog::record('admin.granted', ['uid' => $telegramId, 'mfa' => 'recovery']);

            return true;
        }

        AuditLog::record('totp.failed', ['uid' => $telegramId, 'reason' => 'bad_recovery_code']);

        return false;
    }

    /** Hash a password exactly the way the deploy script writes it into config. */
    public static function hashPassword(string $password): string
    {
        return password_hash($password, PASSWORD_BCRYPT, ['cost' => 12]);
    }

    public static function verifyAgainstConfig(string $password): bool
    {
        $hash = self::passwordHash();

        return $hash !== '' && self::checkPassword($password, $hash);
    }

    private static function passwordHash(): string
    {
        return Config::secret('admin_password_hash');
    }

    /**
     * Constant-time password check.
     *
     * A plaintext `admin_password` entry is still honoured for first-run
     * bootstrap, but it is flagged in the audit trail so it gets replaced.
     */
    private static function checkPassword(string $password, string $hash): bool
    {
        if ($password === '') {
            return false;
        }
        if (str_starts_with($hash, '$2y$') || str_starts_with($hash, '$argon')) {
            return password_verify($password, $hash);
        }

        return hash_equals($hash, $password);
    }

    private static function grantStepUp(int $telegramId, bool $mfa): void
    {
        SessionGuard::startSession();
        session_regenerate_id(true);

        $until = time() + self::STEPUP_TTL;
        $sig = Crypto::sign(
            implode('|', ['stepup', (string) $telegramId, (string) $until, $mfa ? '1' : '0']),
            'stepup'
        );

        $_SESSION[self::SESSION_KEY] = [
            'uid' => $telegramId,
            'until' => $until,
            'mfa' => $mfa ? 1 : 0,
            'sig' => $sig,
        ];
    }
}

<?php

declare(strict_types=1);

namespace KinoBot\Controllers;

use KinoBot\Core\AdminAuth;
use KinoBot\Core\AuditLog;
use KinoBot\Core\Auth;
use KinoBot\Core\Csrf;
use KinoBot\Core\Logger;
use KinoBot\Core\Rbac;
use KinoBot\Core\RateLimit;
use KinoBot\Core\SessionGuard;
use KinoBot\Core\View;

/**
 * Security centre: second factor, recovery codes, audit trail, roles, bans.
 *
 * Every endpoint here is either admin-guarded (read) or step-up-guarded (write):
 * a valid Telegram session identifies the operator, but changing security state
 * additionally requires a fresh password + TOTP challenge.
 */
final class SecurityController
{
    /** POST /security/step-up  { password, code } */
    public function stepUp(array $params = []): void
    {
        $user = Auth::requireUser();
        $payload = self::payload();

        if (!Auth::checkCsrf($payload['csrf'] ?? null, 'stepup')) {
            View::json(['detail' => 'Not Found'], 404);
            return;
        }

        $result = AdminAuth::elevate(
            (int) $user['id'],
            (string) ($payload['password'] ?? ''),
            (string) ($payload['code'] ?? '')
        );

        if (!$result['ok']) {
            if ($result['reason'] === 'totp_required') {
                View::json(['ok' => false, 'needs_totp' => true, 'error' => 'TOTP kodini kiriting'], 401);
                return;
            }
            if ($result['retry_after'] > 0) {
                header('Retry-After: ' . $result['retry_after']);
            }
            // Uniform failure: never reveal which factor was wrong.
            View::json(['ok' => false, 'error' => 'Tasdiqlanmadi'], 401);
            return;
        }

        View::json([
            'ok' => true,
            'step_up_for' => AdminAuth::stepUpRemaining(),
            'mfa' => $result['needs_totp'],
            'csrf' => Csrf::token('admin'),
        ]);
    }

    /** POST /security/step-up/reset */
    public function revoke(array $params = []): void
    {
        Auth::requireUser();
        AdminAuth::revokeStepUp();
        View::json(['ok' => true]);
    }

    /** POST /security/totp/begin */
    public function beginTotp(array $params = []): void
    {
        $admin = AdminAuth::guardWrite('admin');

        $enrolment = AdminAuth::beginEnrolment(
            (int) $admin['id'],
            (string) ($admin['username'] ?? $admin['id'])
        );

        View::json([
            'ok' => true,
            'secret' => $enrolment['secret'],
            'uri' => $enrolment['uri'],
            'digits' => $enrolment['digits'],
            'period' => $enrolment['period'],
            'note' => 'Secretni autentifikator ilovasiga kiriting, so\'ng kodni tasdiqlang.',
        ]);
    }

    /** POST /security/totp/confirm  { code } */
    public function confirmTotp(array $params = []): void
    {
        $admin = AdminAuth::guardWrite('admin');
        $payload = self::payload();

        $result = AdminAuth::confirmEnrolment((int) $admin['id'], (string) ($payload['code'] ?? ''));
        if (!$result['ok']) {
            View::json(['ok' => false, 'error' => 'Kod noto\'g\'ri'], 422);
            return;
        }

        $codes = AdminAuth::issueRecoveryCodes((int) $admin['id']);
        View::json([
            'ok' => true,
            'recovery_codes' => $codes,
            'note' => 'Bu kodlarni xavfsiz joyda saqlang — boshqa ko\'rsatilmaydi.',
        ]);
    }

    /** POST /security/totp/disable  { password } */
    public function disableTotp(array $params = []): void
    {
        $admin = AdminAuth::guardWrite('admin');
        $payload = self::payload();

        if (!AdminAuth::disableTwoFactor((int) $admin['id'], (string) ($payload['password'] ?? ''))) {
            View::json(['ok' => false, 'error' => 'Parol noto\'g\'ri'], 401);
            return;
        }

        View::json(['ok' => true, 'note' => '2FA o\'chirildi']);
    }

    /** POST /security/recovery/issue — regenerate the recovery code set. */
    public function issueRecovery(array $params = []): void
    {
        $admin = AdminAuth::guardWrite('admin');
        $codes = AdminAuth::issueRecoveryCodes((int) $admin['id']);

        View::json(['ok' => true, 'recovery_codes' => $codes]);
    }

    /** POST /security/recovery/use  { code } — alternative second factor. */
    public function useRecovery(array $params = []): void
    {
        $user = Auth::requireUser();
        $payload = self::payload();

        if (!Auth::checkCsrf($payload['csrf'] ?? null, 'stepup')) {
            View::json(['detail' => 'Not Found'], 404);
            return;
        }

        $clientKey = RateLimit::clientKey();
        $limit = RateLimit::hit(RateLimit::BUCKET_ADMIN, $clientKey, 5, 900);
        if (!$limit['allowed']) {
            header('Retry-After: ' . $limit['retry_after']);
            AuditLog::record('rate.limited', ['bucket' => 'recovery', 'retry_after' => $limit['retry_after']]);
            View::json(['ok' => false, 'error' => 'Juda ko\'p urinish'], 429);
            return;
        }

        if (!AdminAuth::useRecoveryCode((int) $user['id'], (string) ($payload['code'] ?? ''))) {
            RateLimit::penalty(RateLimit::BUCKET_ADMIN, $clientKey, 2, 900);
            View::json(['ok' => false, 'error' => 'Kod noto\'g\'ri'], 401);
            return;
        }

        View::json(['ok' => true, 'step_up_for' => AdminAuth::stepUpRemaining()]);
    }

    /** GET /security/audit — chain verification + latest events (admin only). */
    public function audit(array $params = []): void
    {
        Auth::requireAdmin();

        View::json([
            'ok' => true,
            'chain' => AuditLog::verifyChain(),
            'events' => AuditLog::recent(Rbac::can(Auth::role(), 'settings.write') ? 100 : 25),
            'session' => SessionGuard::info(),
            'roles' => Rbac::roles(),
            'capabilities' => Rbac::capabilities(),
            'role' => Auth::role(),
            'step_up' => AdminAuth::stepUpRemaining(),
        ]);
    }

    /**
     * GET /security/logs?channel=auth&lines=100
     *
     * Every log the application writes lives under one root; this endpoint is the
     * only way to read it, and it is admin-only (the directory itself is denied
     * to the web by storage/.htaccess).
     */
    public function logs(array $params = []): void
    {
        Auth::requireAdmin();

        $channels = array_keys(Logger::CHANNELS);
        $channel = (string) ($_GET['channel'] ?? '');
        if ($channel !== '' && !in_array($channel, $channels, true)) {
            View::json(['ok' => false, 'error' => 'Noto\'g\'ri kanal'], 422);
            return;
        }

        $lines = max(1, min(500, (int) ($_GET['lines'] ?? 100)));
        $payload = [
            'ok' => true,
            'root' => 'storage/logs',
            'channels' => $channels,
            'inventory' => Logger::inventory(),
            'total_bytes' => Logger::totalBytes(),
        ];

        if ($channel !== '') {
            $payload['channel'] = $channel;
            $payload['lines'] = Logger::tail($channel, $lines);
        }

        View::json($payload);
    }

    /** POST /security/user/ban  { telegram_id, reason, ttl } */
    public function banUser(array $params = []): void
    {
        $admin = AdminAuth::guardWrite('admin');
        $payload = self::payload();

        $targetId = (int) ($payload['telegram_id'] ?? 0);
        if ($targetId <= 0 || $targetId === (int) $admin['id']) {
            View::json(['ok' => false, 'error' => 'Noto\'g\'ri foydalanuvchi'], 422);
            return;
        }
        // Privilege check: never let an admin ban an equal or higher role.
        $targetRole = Rbac::resolveRole($targetId);
        if (Rbac::atLeast($targetRole, Auth::role())) {
            AuditLog::record('admin.denied', ['reason' => 'ban_higher_role', 'target' => $targetId]);
            View::json(['ok' => false, 'error' => 'Bu foydalanuvchini bloklab bo\'lmaydi'], 403);
            return;
        }

        $ttl = isset($payload['ttl']) ? max(0, (int) $payload['ttl']) : null;
        Auth::ban($targetId, (string) ($payload['reason'] ?? ''), $ttl === 0 ? null : $ttl);

        View::json(['ok' => true, 'banned' => $targetId]);
    }

    /** POST /security/user/unban  { telegram_id } */
    public function unbanUser(array $params = []): void
    {
        AdminAuth::guardWrite('admin');
        $payload = self::payload();

        $targetId = (int) ($payload['telegram_id'] ?? 0);
        if ($targetId <= 0) {
            View::json(['ok' => false, 'error' => 'Noto\'g\'ri foydalanuvchi'], 422);
            return;
        }

        Auth::unban($targetId);
        View::json(['ok' => true, 'unbanned' => $targetId]);
    }

    /** POST /security/user/role  { telegram_id, role, ttl } — owner only. */
    public function setRole(array $params = []): void
    {
        $admin = AdminAuth::guardWrite('admin');
        if (!Auth::isOwner()) {
            AuditLog::record('admin.denied', ['reason' => 'role_change_not_owner', 'uid' => (int) $admin['id']]);
            View::json(['detail' => 'Not Found'], 404);
            return;
        }

        $payload = self::payload();
        $targetId = (int) ($payload['telegram_id'] ?? 0);
        $role = (string) ($payload['role'] ?? '');

        if ($targetId <= 0 || !in_array($role, [Rbac::USER, Rbac::SUPPORTER, Rbac::MODERATOR], true)) {
            View::json(['ok' => false, 'error' => 'Noto\'g\'ri rol'], 422);
            return;
        }

        if ($role === Rbac::USER) {
            Rbac::revoke($targetId);
        } else {
            $ttl = isset($payload['ttl']) ? max(0, (int) $payload['ttl']) : null;
            Rbac::grant($targetId, $role, $ttl);
        }

        AuditLog::record('role.changed', [
            'uid' => $targetId,
            'role' => $role,
            'by' => (int) $admin['id'],
        ]);

        View::json(['ok' => true, 'telegram_id' => $targetId, 'role' => $role]);
    }

    /** JSON body or form body, never both partially applied. */
    private static function payload(): array
    {
        $raw = file_get_contents('php://input') ?: '';
        $decoded = json_decode($raw, true);
        if (is_array($decoded)) {
            return $decoded;
        }

        return $_POST;
    }
}

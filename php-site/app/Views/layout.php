<?php
/** @var string $content */
/** @var string $title */
/** @var array|null $user */
use KinoBot\Core\AdminAuth;
use KinoBot\Core\Auth;
use KinoBot\Core\Config;
use KinoBot\Core\Csrf;
use KinoBot\Core\Rbac;
$user = $user ?? Auth::user();
$role = (string) ($user['role'] ?? ($user === null ? Rbac::GUEST : Rbac::USER));
$nav = $nav ?? '';
// Elevated CSRF tokens exist only for admins: a guest page must not even carry
// the field, so a leaked page cannot advertise the admin surface.
$isAdmin = Rbac::atLeast($role, Rbac::ADMIN);
?>
<!DOCTYPE html>
<html lang="uz" class="dark">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0, viewport-fit=cover">
<meta name="theme-color" content="#161616">
<meta name="description" content="<?= Config::e((string) Config::get('app_tagline')) ?>">
<meta name="csrf" content="<?= Config::e(Csrf::token('default')) ?>">
<?php if ($isAdmin): ?>
<meta name="csrf-admin" content="<?= Config::e(Csrf::token('admin')) ?>">
<meta name="csrf-stepup" content="<?= Config::e(Csrf::token('stepup')) ?>">
<meta name="step-up" content="<?= (int) AdminAuth::stepUpRemaining() ?>">
<?php endif; ?>
<meta name="role" content="<?= Config::e($role) ?>">
<title><?= Config::e($title ?? (string) Config::get('app_name')) ?></title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link rel="stylesheet"
      href="https://fonts.googleapis.com/css2?family=Manrope:wght@400;500;600;700;800&display=swap">
<script src="https://telegram.org/js/telegram-web-app.js"></script>
<link rel="stylesheet" href="<?= Config::e(Config::asset('css/app.css')) ?>">
</head>
<body data-role="<?= Config::e($role) ?>" data-nav="<?= Config::e($nav) ?>">
<header class="topbar">
  <a class="brand" href="<?= Config::e(Config::url('/')) ?>">
    <span class="brand-mark" aria-hidden="true">
      <svg viewBox="0 0 24 24" fill="none">
        <rect x="3" y="6" width="18" height="12" rx="2.5" stroke="currentColor" stroke-width="1.8"/>
        <path d="M8 6v12M16 6v12" stroke="currentColor" stroke-width="1.4" opacity=".5"/>
        <circle cx="5.6" cy="9" r=".85" fill="currentColor"/>
        <circle cx="5.6" cy="15" r=".85" fill="currentColor"/>
      </svg>
    </span>
    <span class="brand-text"><?= Config::e((string) Config::get('app_name')) ?></span>
  </a>

  <form class="search" action="<?= Config::e(Config::url('/search')) ?>" method="get" role="search">
    <input type="search" name="q" placeholder="Kino yoki serial qidirish"
           value="<?= Config::e((string) ($_GET['q'] ?? '')) ?>" aria-label="Qidiruv">
    <button type="submit" aria-label="Qidirish">
      <svg viewBox="0 0 24 24" fill="none" aria-hidden="true">
        <circle cx="11" cy="11" r="6.5" stroke="currentColor" stroke-width="1.9"/>
        <path d="M16 16l4.5 4.5" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"/>
      </svg>
    </button>
  </form>

  <nav class="nav">
    <a href="<?= Config::e(Config::url('/catalog')) ?>">Kinolar</a>
    <a href="<?= Config::e(Config::url('/series')) ?>">Seriallar</a>
    <?php if ($user !== null): ?>
      <span class="who" title="<?= Config::e((string) ($user['name'] ?? '') . ' · ' . $role) ?>">
        <?= Config::e(mb_substr((string) ($user['name'] ?? 'Foydalanuvchi'), 0, 14)) ?>
      </span>
      <?php if (Rbac::atLeast($role, Rbac::MODERATOR)): ?>
        <span class="badge badge-<?= Config::e($role === Rbac::OWNER ? 'pro' : 'basic') ?>"><?= Config::e($role) ?></span>
      <?php endif; ?>
      <?php if (Auth::isAdmin()): ?>
        <a class="pill" href="<?= Config::e(Config::url('/admin')) ?>">Admin</a>
      <?php endif; ?>
    <?php else: ?>
      <span class="pill muted">Telegram</span>
    <?php endif; ?>
  </nav>
</header>

<main class="container">
  <?= $content ?>
</main>

<footer class="footer">
  <p>
    <?= Config::e((string) Config::get('app_name')) ?> ·
    <a href="<?= Config::e((string) Config::get('support_url')) ?>" target="_blank" rel="noopener">Yordam</a>
  </p>
  <p class="hint">Ilova Telegram orqali ochilganda hisobingiz avtomatik ulanadi.</p>
</footer>

<nav class="bottomnav" aria-label="Asosiy navigatsiya">
  <a href="<?= Config::e(Config::url('/')) ?>" data-nav="home">
    <svg viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <path d="M4 10.5L12 4l8 6.5V19a1 1 0 0 1-1 1h-4.5v-5.5h-5V20H5a1 1 0 0 1-1-1z"
            stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"/>
    </svg>
    <span>Asosiy</span>
  </a>
  <a href="<?= Config::e(Config::url('/catalog')) ?>" data-nav="catalog">
    <svg viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <rect x="3.5" y="6" width="17" height="12" rx="2.5" stroke="currentColor" stroke-width="1.8"/>
      <path d="M8 6v12M16 6v12" stroke="currentColor" stroke-width="1.5" opacity=".55"/>
      <circle cx="6" cy="9" r=".9" fill="currentColor"/><circle cx="6" cy="15" r=".9" fill="currentColor"/>
    </svg>
    <span>Kinolar</span>
  </a>
  <a href="<?= Config::e(Config::url('/search')) ?>" data-nav="search">
    <svg viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <circle cx="11" cy="11" r="6.5" stroke="currentColor" stroke-width="1.9"/>
      <path d="M16 16l4.5 4.5" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"/>
    </svg>
    <span>Qidiruv</span>
  </a>
  <a href="<?= Config::e(Config::url('/series')) ?>" data-nav="series">
    <svg viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <rect x="3" y="7.5" width="18" height="11.5" rx="2.5" stroke="currentColor" stroke-width="1.8"/>
      <path d="M8 7.5L10.5 4M16 7.5L18.5 4" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/>
    </svg>
    <span>Seriallar</span>
  </a>
</nav>

<script src="<?= Config::e(Config::asset('js/app.js')) ?>" defer></script>
</body>
</html>

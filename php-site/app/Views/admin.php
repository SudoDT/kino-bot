<?php
/** @var array $stats */
/** @var array $movies */
/** @var array $user */
/** @var string $csrf */
/** @var string $csrfStepUp */
/** @var bool $dbReady */
/** @var string $role */
/** @var int $stepUp */
/** @var bool $totpEnrolled */
/** @var array $session */
/** @var array $audit */
use KinoBot\Core\Config;
?>
<section class="block">
  <div class="block-head">
    <h2>Admin panel</h2>
    <form method="post" action="<?= Config::e(Config::url('/admin/logout')) ?>" style="display:inline">
      <input type="hidden" name="csrf" value="<?= Config::e($csrf) ?>">
      <button class="btn btn-ghost btn-sm" type="submit">Chiqish</button>
    </form>
  </div>

  <p class="muted">
    Kirgan: <strong><?= Config::e((string) ($user['name'] ?? '')) ?></strong>
    · Rol: <span class="badge badge-basic"><?= Config::e($role) ?></span>
    · Baza: <strong><?= $dbReady ? 'MySQL ulangan' : 'sozlanmagan (demo ma\'lumot)' ?></strong>
  </p>

  <div class="stats">
    <div class="stat"><strong><?= (int) $stats['movies'] ?></strong><span>kino</span></div>
    <div class="stat"><strong><?= (int) $stats['series'] ?></strong><span>serial</span></div>
    <div class="stat"><strong><?= (int) $stats['genres'] ?></strong><span>janr</span></div>
  </div>
</section>

<?php /* ---------- security centre: step-up + 2FA ---------- */ ?>
<section class="block">
  <div class="block-head">
    <h2>Xavfsizlik</h2>
    <span class="badge badge-<?= $stepUp > 0 ? 'free' : 'pro' ?>">
      <?= $stepUp > 0 ? 'Tasdiqlangan · ' . (int) floor($stepUp / 60) . ' daq' : 'Qayta tasdiqlash kerak' ?>
    </span>
  </div>

  <?php if ($stepUp <= 0): ?>
    <p class="muted">
      Kino qo'shish yoki o'chirish uchun parol<?= $totpEnrolled ? ' va 2FA kodi' : '' ?> bilan qayta tasdiqlang.
    </p>
    <form class="form" data-stepup>
      <input type="hidden" name="csrf" value="<?= Config::e($csrfStepUp) ?>">
      <label>Parol
        <input type="password" name="password" autocomplete="current-password" required>
      </label>
      <?php if ($totpEnrolled): ?>
        <label>2FA kodi
          <input type="text" name="code" inputmode="numeric" pattern="[0-9]{6}"
                 maxlength="6" placeholder="123456" autocomplete="one-time-code">
        </label>
      <?php endif; ?>
      <button class="btn btn-primary" type="submit">Tasdiqlash</button>
      <p class="muted" data-stepup-status></p>
    </form>
  <?php else: ?>
    <p class="muted">
      2FA: <strong><?= $totpEnrolled ? 'yoqilgan' : 'yoqilmagan' ?></strong>
      · Sessiya: <?= (int) floor($session['expires_in'] / 60) ?> daq qoldi
    </p>
    <form method="post" action="<?= Config::e(Config::url('/security/step-up/reset')) ?>" style="display:inline">
      <input type="hidden" name="csrf" value="<?= Config::e($csrf) ?>">
      <button class="btn btn-ghost btn-sm" type="submit">Tasdiqni bekor qilish</button>
    </form>
  <?php endif; ?>
</section>

<?php if ($audit !== []): ?>
<section class="block">
  <div class="block-head"><h2>Xavfsizlik jurnali</h2></div>
  <div class="table-wrap">
    <table class="table">
      <thead><tr><th>Vaqt</th><th>Hodisa</th><th>Foydalanuvchi</th><th>IP</th></tr></thead>
      <tbody>
        <?php foreach ($audit as $event): ?>
          <tr>
            <td><code><?= Config::e((string) ($event['ts'] ?? '')) ?></code></td>
            <td><?= Config::e((string) ($event['event'] ?? '')) ?></td>
            <td><?= Config::e((string) ($event['uid'] ?? '—')) ?></td>
            <td><code><?= Config::e((string) ($event['ip'] ?? '—')) ?></code></td>
          </tr>
        <?php endforeach; ?>
      </tbody>
    </table>
  </div>
</section>
<?php endif; ?>

<section class="block">
  <div class="block-head"><h2>Kino qo'shish</h2></div>

  <form class="form" method="post" action="<?= Config::e(Config::url('/admin/movie/save')) ?>">
    <input type="hidden" name="csrf" value="<?= Config::e($csrf) ?>">
    <label>Sarlavha
      <input type="text" name="title" required maxlength="255" placeholder="Kino nomi">
    </label>
    <label>Slug (lotin, `-` bilan)
      <input type="text" name="slug" required pattern="[a-z0-9\-]{2,120}" placeholder="kino-nomi">
    </label>
    <label>Yil
      <input type="number" name="release_year" min="1900" max="2100" placeholder="2026">
    </label>
    <label>Kirish darajasi
      <select name="access_level">
        <option value="free">Bepul</option>
        <option value="basic">Basic</option>
        <option value="pro">PRO</option>
      </select>
    </label>
    <button class="btn btn-primary" type="submit">Saqlash</button>
  </form>
</section>

<section class="block">
  <div class="block-head"><h2>Kinolar ro'yxati</h2></div>
  <div class="table-wrap">
    <table class="table">
      <thead>
        <tr><th>ID</th><th>Slug</th><th>Nomi</th><th>Yil</th><th>Daraja</th><th></th></tr>
      </thead>
      <tbody>
        <?php foreach ($movies as $movie): ?>
          <tr>
            <td><?= (int) $movie['id'] ?></td>
            <td><code><?= Config::e((string) $movie['slug']) ?></code></td>
            <td><?= Config::e((string) $movie['title']) ?></td>
            <td><?= (int) ($movie['release_year'] ?? 0) ?></td>
            <td><span class="badge badge-<?= Config::e((string) $movie['access_level']) ?>">
              <?= Config::e(strtoupper((string) $movie['access_level'])) ?></span></td>
            <td>
              <form method="post" action="<?= Config::e(Config::url('/admin/movie/delete')) ?>"
                    onsubmit="return confirm('O\'chirilsinmi?')">
                <input type="hidden" name="csrf" value="<?= Config::e($csrf) ?>">
                <input type="hidden" name="id" value="<?= (int) $movie['id'] ?>">
                <button class="btn btn-danger btn-sm" type="submit">O'chirish</button>
              </form>
            </td>
          </tr>
        <?php endforeach; ?>
        <?php if ($movies === []): ?>
          <tr><td colspan="6" class="muted">Kinolar yo'q</td></tr>
        <?php endif; ?>
      </tbody>
    </table>
  </div>
</section>

<?php
/** @var array $movie */
/** @var bool $isFavorite */
use KinoBot\Core\Auth;
use KinoBot\Core\Config;
$level = (string) ($movie['access_level'] ?? 'free');
$label = ['free' => 'Bepul', 'basic' => 'Basic tarif', 'pro' => 'PRO tarif'][$level] ?? 'Bepul';
?>
<a class="back" href="<?= Config::e(Config::url('/catalog')) ?>">
  <svg class="ico" viewBox="0 0 24 24" fill="none" aria-hidden="true">
    <path d="M14 6l-6 6 6 6" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>
  </svg>
  Kinolar
</a>

<?php
  // Deterministic poster art for the detail page when no image exists.
  $dSeed = crc32((string) ($movie['slug'] ?? $movie['title'] ?? 'kino'));
  $dH1 = $dSeed % 360;
  $dH2 = ($dH1 + 42 + ($dSeed >> 9) % 70) % 360;
  $dInitial = mb_strtoupper(mb_substr((string) $movie['title'], 0, 1));
?>
<section class="detail">
  <div class="detail-poster">
    <?php if (!empty($movie['poster_path'])): ?>
      <img src="<?= Config::e(Config::url((string) $movie['poster_path'])) ?>"
           alt="<?= Config::e((string) $movie['title']) ?>"
           width="300" height="450" decoding="async">
    <?php else: ?>
      <span class="card-fallback" data-art aria-hidden="true"
            style="--h1:<?= (int) $dH1 ?>;--h2:<?= (int) $dH2 ?>">
        <span class="art-glyph"><?= Config::e($dInitial) ?></span>
      </span>
    <?php endif; ?>
  </div>

  <div class="detail-body">
    <h1><?= Config::e((string) $movie['title']) ?></h1>
    <?php if (!empty($movie['title_ru'])): ?>
      <p class="muted"><?= Config::e((string) $movie['title_ru']) ?></p>
    <?php endif; ?>

    <p class="detail-meta">
      <?php if (!empty($movie['release_year'])): ?><span><?= (int) $movie['release_year'] ?></span><?php endif; ?>
      <?php if (!empty($movie['genre'])): ?><span><?= Config::e((string) $movie['genre']) ?></span><?php endif; ?>
      <?php if (!empty($movie['duration_seconds'])): ?>
        <span><?= (int) floor($movie['duration_seconds'] / 60) ?> daqiqa</span>
      <?php endif; ?>
      <?php if (!empty($movie['imdb_rating'])): ?>
        <span class="gold">
          <svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3.5l2.6 5.3 5.9.9-4.2 4.1 1 5.8-5.3-2.8-5.3 2.8 1-5.8L3.5 9.7l5.9-.9z" fill="currentColor"/></svg>
          <?= Config::e(number_format((float) $movie['imdb_rating'], 1)) ?>
        </span>
      <?php endif; ?>
      <span class="badge badge-<?= Config::e($level) ?>"><?= Config::e($label) ?></span>
    </p>

    <div class="player-wrap">
      <video id="player" class="player" controls playsinline preload="metadata"
             poster="<?= Config::e((string) ($movie['poster_path'] ? Config::url((string) $movie['poster_path']) : '')) ?>">
        <source src="" type="application/x-mpegURL">
        Brauzeringiz video o'ynata olmaydi.
      </video>
      <div class="player-note" id="player-note">
        <strong>Video manba ulanmagan</strong>
        <p class="muted">
          Bu PHP nusxa katalog va autentifikatsiya uchun. Video oqimi
          asosiy FastAPI backend + HLS orqali beriladi.
        </p>
      </div>
    </div>

    <div class="actions">
      <?php if (Auth::check()): ?>
        <button class="btn btn-ghost" data-favorite="<?= (int) $movie['id'] ?>"
                aria-pressed="<?= $isFavorite ? 'true' : 'false' ?>">
          <svg class="ico" viewBox="0 0 24 24" <?= $isFavorite ? 'fill="currentColor"' : 'fill="none"' ?> aria-hidden="true">
            <path d="M12 20s-7-4.35-7-9a4 4 0 0 1 7-2.65A4 4 0 0 1 19 11c0 4.65-7 9-7 9z"
                  stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"/>
          </svg>
          <span data-favorite-label><?= $isFavorite ? 'Sevimlilarda' : 'Sevimlilarga' ?></span>
        </button>
      <?php else: ?>
        <a class="btn btn-primary" href="<?= Config::e((string) Config::get('webapp_url')) ?>">
          Telegram orqali kirish
        </a>
      <?php endif; ?>
      <a class="btn btn-ghost" href="<?= Config::e(Config::url('/catalog')) ?>">Boshqa kinolar</a>
    </div>

    <?php if (!empty($movie['description'])): ?>
      <div class="prose">
        <h2>Tavsif</h2>
        <p><?= Config::e((string) $movie['description']) ?></p>
      </div>
    <?php endif; ?>
  </div>
</section>

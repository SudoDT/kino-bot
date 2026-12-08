<?php
/** @var array|null $hero */
/** @var array $movies */
/** @var array $series */
/** @var array $genres */
/** @var array $stats */
use KinoBot\Core\Config;
use KinoBot\Core\View;
?>
<?php if ($hero !== null): ?>
<?php
  // Same deterministic art as the cards, so the hero never looks empty when the
  // catalogue has no poster yet (demo mode / freshly seeded DB).
  $heroSeed = crc32((string) ($hero['slug'] ?? $hero['title'] ?? 'kino'));
  $heroH1 = $heroSeed % 360;
  $heroH2 = ($heroH1 + 42 + ($heroSeed >> 9) % 70) % 360;
?>
<section class="hero">
  <div class="hero-art">
    <?php if (!empty($hero['poster_path'])): ?>
      <img src="<?= Config::e(Config::url((string) $hero['poster_path'])) ?>"
           alt="" aria-hidden="true" fetchpriority="high" decoding="async">
    <?php else: ?>
      <span class="hero-art-fallback" aria-hidden="true"
            style="--h1:<?= (int) $heroH1 ?>;--h2:<?= (int) $heroH2 ?>"></span>
    <?php endif; ?>
  </div>
  <div class="hero-body">
    <span class="chip">Premyera</span>
    <h1><?= Config::e((string) $hero['title']) ?></h1>
    <p class="hero-meta">
      <?php if (!empty($hero['release_year'])): ?><span><?= (int) $hero['release_year'] ?></span><?php endif; ?>
      <?php if (!empty($hero['imdb_rating'])): ?>
        <span class="gold"><svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3.5l2.6 5.3 5.9.9-4.2 4.1 1 5.8-5.3-2.8-5.3 2.8 1-5.8L3.5 9.7l5.9-.9z" fill="currentColor"/></svg>
        <?= Config::e(number_format((float) $hero['imdb_rating'], 1)) ?></span>
      <?php endif; ?>
      <?php if (!empty($hero['genre'])): ?><span><?= Config::e((string) $hero['genre']) ?></span><?php endif; ?>
      <?php if (!empty($hero['duration_seconds'])): ?>
        <span><?= (int) floor($hero['duration_seconds'] / 60) ?> daq</span>
      <?php endif; ?>
    </p>
    <div class="hero-actions">
      <a class="btn btn-primary" href="<?= Config::e(Config::url('/movie/' . rawurlencode((string) $hero['slug']))) ?>">
        <svg class="ico" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
          <path d="M9 7.5v9l7.5-4.5z"/>
        </svg>
        Tomosha qilish
      </a>
      <a class="btn btn-ghost" href="<?= Config::e(Config::url('/catalog')) ?>">Barcha kinolar</a>
    </div>
  </div>
</section>
<?php endif; ?>

<section class="stats">
  <div class="stat"><strong><?= (int) $stats['movies'] ?></strong><span>kino</span></div>
  <div class="stat"><strong><?= (int) $stats['series'] ?></strong><span>serial</span></div>
  <div class="stat"><strong><?= (int) $stats['genres'] ?></strong><span>janr</span></div>
</section>

<?php if ($genres !== []): ?>
<section class="block">
  <div class="block-head"><h2>Janrlar</h2></div>
  <div class="chips">
    <?php foreach ($genres as $slug => $name): ?>
      <a class="chip-sm" href="<?= Config::e(Config::url('/catalog?genre=' . rawurlencode((string) $slug))) ?>">
        <?= Config::e((string) $name) ?>
      </a>
    <?php endforeach; ?>
  </div>
</section>
<?php endif; ?>

<section class="block">
  <div class="block-head">
    <h2>Yangi kinolar</h2>
    <a class="more" href="<?= Config::e(Config::url('/catalog')) ?>">
      Barchasi
      <svg class="ico" viewBox="0 0 24 24" fill="none" aria-hidden="true">
        <path d="M10 6l6 6-6 6" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>
      </svg>
    </a>
  </div>
  <div class="grid">
    <?php foreach ($movies as $item): ?>
      <?php $kind = 'movie'; require __DIR__ . '/partials/card.php'; ?>
    <?php endforeach; ?>
  </div>
</section>

<section class="block">
  <div class="block-head">
    <h2>Seriallar</h2>
    <a class="more" href="<?= Config::e(Config::url('/series')) ?>">
      Barchasi
      <svg class="ico" viewBox="0 0 24 24" fill="none" aria-hidden="true">
        <path d="M10 6l6 6-6 6" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>
      </svg>
    </a>
  </div>
  <div class="grid">
    <?php foreach ($series as $item): ?>
      <?php $kind = 'series'; require __DIR__ . '/partials/card.php'; ?>
    <?php endforeach; ?>
  </div>
</section>

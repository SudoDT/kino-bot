<?php
/** Reusable movie card. Expects $item (array) and optional $kind. */
use KinoBot\Core\Config;
$kind = $kind ?? 'movie';
$link = $kind === 'series'
    ? Config::url('/series/' . rawurlencode((string) $item['slug']))
    : Config::url('/movie/' . rawurlencode((string) $item['slug']));
$level = (string) ($item['access_level'] ?? 'free');
$label = ['free' => 'Bepul', 'basic' => 'Basic', 'pro' => 'PRO'][$level] ?? 'Bepul';
$poster = $item['poster_path'] ?? null;
$duration = isset($item['duration_seconds']) && $item['duration_seconds']
    ? (int) floor($item['duration_seconds'] / 60) . ' daq' : '';
$title = (string) $item['title'];
// Fallback for a missing poster: the first letter, as a big gradient glyph.
$initial = mb_strtoupper(mb_substr($title, 0, 1));
// Deterministic hue pair from the slug, so every demo title gets its own
// stable poster colour instead of an identical grey tile.
$seed = crc32((string) ($item['slug'] ?? $title));
$hue1 = $seed % 360;
$hue2 = ($hue1 + 38 + ($seed >> 9) % 74) % 360;
?>
<a class="card" href="<?= Config::e($link) ?>">
  <div class="card-poster">
    <?php if ($poster): ?>
      <img src="<?= Config::e(Config::url((string) $poster)) ?>"
           alt="<?= Config::e($title) ?>" loading="lazy" decoding="async"
           width="300" height="450">
    <?php else: ?>
      <span class="card-fallback" data-art aria-hidden="true"
            style="--h1:<?= (int) $hue1 ?>;--h2:<?= (int) $hue2 ?>">
        <span class="art-glyph"><?= Config::e($initial) ?></span>
      </span>
    <?php endif; ?>

    <span class="badge badge-<?= Config::e($level) ?>">
      <?php if ($level !== 'free'): ?>
        <svg class="ico" viewBox="0 0 24 24" fill="none" aria-hidden="true">
          <rect x="4" y="10" width="16" height="10" rx="2.5" stroke="currentColor" stroke-width="1.8"/>
          <path d="M8 10V7.5a4 4 0 0 1 8 0V10" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/>
        </svg>
      <?php endif; ?>
      <?= Config::e($label) ?>
    </span>

    <?php if (!empty($item['imdb_rating'])): ?>
      <span class="rating">
        <svg class="ico" viewBox="0 0 24 24" aria-hidden="true">
          <path d="M12 3.5l2.6 5.3 5.9.9-4.2 4.1 1 5.8-5.3-2.8-5.3 2.8 1-5.8L3.5 9.7l5.9-.9z"
                fill="currentColor"/>
        </svg>
        <?= Config::e(number_format((float) $item['imdb_rating'], 1)) ?>
      </span>
    <?php endif; ?>

    <?php if ($kind === 'series' && !empty($item['episodes_count'])): ?>
      <span class="episodes"><?= (int) $item['episodes_count'] ?> qism</span>
    <?php endif; ?>

    <span class="play" aria-hidden="true">
      <svg viewBox="0 0 24 24" fill="currentColor"><path d="M9 7.5v9l7.5-4.5z"/></svg>
    </span>
  </div>
  <div class="card-body">
    <h3><?= Config::e($title) ?></h3>
    <p>
      <?php if (!empty($item['release_year'])): ?><?= (int) $item['release_year'] ?><?php endif; ?>
      <?php if ($duration !== ''): ?> · <?= Config::e($duration) ?><?php endif; ?>
      <?php if (!empty($item['genre'])): ?> · <?= Config::e((string) $item['genre']) ?><?php endif; ?>
    </p>
  </div>
</a>

<?php
/** @var string $heading */
/** @var string $kind */
/** @var array $items */
/** @var array $genres */
/** @var string $q */
/** @var string $genre */
/** @var int $page */
/** @var bool $hasNext */
use KinoBot\Core\Config;
?>
<section class="block">
  <div class="block-head">
    <h2><?= Config::e($heading) ?></h2>
    <span class="muted"><?= count($items) ?> ta natija</span>
  </div>

  <?php if ($kind === 'movie' && $genres !== []): ?>
    <div class="chips">
      <a class="chip-sm <?= $genre === '' ? 'active' : '' ?>"
         href="<?= Config::e(Config::url('/catalog' . ($q !== '' ? '?q=' . rawurlencode($q) : ''))) ?>">Barchasi</a>
      <?php foreach ($genres as $slug => $name): ?>
        <a class="chip-sm <?= $genre === $slug ? 'active' : '' ?>"
           href="<?= Config::e(Config::url('/catalog?genre=' . rawurlencode((string) $slug) . ($q !== '' ? '&q=' . rawurlencode($q) : ''))) ?>">
          <?= Config::e((string) $name) ?>
        </a>
      <?php endforeach; ?>
    </div>
  <?php endif; ?>

  <?php if ($items === []): ?>
    <div class="empty">
      <span class="empty-icon" aria-hidden="true">
        <svg viewBox="0 0 24 24" fill="none">
          <rect x="3" y="6.5" width="18" height="11" rx="2.5" stroke="currentColor" stroke-width="1.6"/>
          <path d="M10 10.5v3l3-1.5z" fill="currentColor" stroke="none"/>
        </svg>
      </span>
      <h3>Hech narsa topilmadi</h3>
      <p class="muted">Boshqa janr yoki qidiruv so'zini sinab ko'ring.</p>
      <a class="btn btn-ghost" href="<?= Config::e(Config::url('/' . ($kind === 'series' ? 'series' : 'catalog'))) ?>">
        Filtrni tozalash
      </a>
    </div>
  <?php else: ?>
    <div class="grid">
      <?php foreach ($items as $item): ?>
        <?php require __DIR__ . '/partials/card.php'; ?>
      <?php endforeach; ?>
    </div>

    <nav class="pager">
      <?php
        $base = $kind === 'series' ? '/series' : '/catalog';
        $params = array_filter(['q' => $q, 'genre' => $genre], static fn ($v) => $v !== '');
      ?>
      <?php if ($page > 1): ?>
        <?php $params['page'] = $page - 1; ?>
        <a class="btn btn-ghost" href="<?= Config::e(Config::url($base . '?' . http_build_query($params))) ?>">
          <svg class="ico" viewBox="0 0 24 24" fill="none" aria-hidden="true">
            <path d="M14 6l-6 6 6 6" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>
          </svg>
          Oldingi
        </a>
      <?php endif; ?>
      <span class="muted">Sahifa <?= (int) $page ?></span>
      <?php if ($hasNext): ?>
        <?php $params['page'] = $page + 1; ?>
        <a class="btn btn-ghost" href="<?= Config::e(Config::url($base . '?' . http_build_query($params))) ?>">
          Keyingi
          <svg class="ico" viewBox="0 0 24 24" fill="none" aria-hidden="true">
            <path d="M10 6l6 6-6 6" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>
          </svg>
        </a>
      <?php endif; ?>
    </nav>
  <?php endif; ?>
</section>

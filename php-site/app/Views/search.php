<?php
/** @var string $q */
/** @var array $movies */
/** @var array $series */
use KinoBot\Core\Config;
?>
<section class="block">
  <div class="block-head"><h2>Qidiruv</h2></div>

  <form class="search search-lg" action="<?= Config::e(Config::url('/search')) ?>" method="get">
    <input type="search" name="q" placeholder="Kino yoki serial nomi"
           value="<?= Config::e($q) ?>" autofocus aria-label="Qidiruv">
    <button type="submit">Qidirish</button>
  </form>

  <?php if ($q === ''): ?>
    <div class="empty">
      <span class="empty-icon" aria-hidden="true">
        <svg viewBox="0 0 24 24" fill="none">
          <circle cx="11" cy="11" r="6.5" stroke="currentColor" stroke-width="1.7"/>
          <path d="M16 16l4.5 4.5" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/>
        </svg>
      </span>
      <h3>Kamida 2 harf kiriting</h3>
      <p class="muted">Nom bo'yicha tezkor qidiruv.</p>
    </div>
  <?php else: ?>
    <p class="muted">"<?= Config::e($q) ?>" bo'yicha natijalar</p>

    <?php if ($movies !== []): ?>
      <h3 class="section-mini">Kinolar</h3>
      <div class="grid">
        <?php foreach ($movies as $item): ?>
          <?php $kind = 'movie'; require __DIR__ . '/partials/card.php'; ?>
        <?php endforeach; ?>
      </div>
    <?php endif; ?>

    <?php if ($series !== []): ?>
      <h3 class="section-mini">Seriallar</h3>
      <div class="grid">
        <?php foreach ($series as $item): ?>
          <?php $kind = 'series'; require __DIR__ . '/partials/card.php'; ?>
        <?php endforeach; ?>
      </div>
    <?php endif; ?>

    <?php if ($movies === [] && $series === []): ?>
      <div class="empty">
        <span class="empty-icon" aria-hidden="true">
          <svg viewBox="0 0 24 24" fill="none">
            <circle cx="11" cy="11" r="6.5" stroke="currentColor" stroke-width="1.6"/>
            <path d="M16 16l4.5 4.5M9 11h4" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/>
          </svg>
        </span>
        <h3>Natija topilmadi</h3>
        <p class="muted">Boshqa nom bilan urinib ko'ring.</p>
      </div>
    <?php endif; ?>
  <?php endif; ?>
</section>

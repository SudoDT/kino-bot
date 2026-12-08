<?php
/** @var array $show */
use KinoBot\Core\Config;
$level = (string) ($show['access_level'] ?? 'free');
$label = ['free' => 'Bepul', 'basic' => 'Basic tarif', 'pro' => 'PRO tarif'][$level] ?? 'Bepul';
?>
<a class="back" href="<?= Config::e(Config::url('/series')) ?>">
  <svg class="ico" viewBox="0 0 24 24" fill="none" aria-hidden="true">
    <path d="M14 6l-6 6 6 6" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>
  </svg>
  Seriallar
</a>

<section class="detail">
  <div class="detail-poster">
    <?php if (!empty($show['poster_path'])): ?>
      <img src="<?= Config::e(Config::url((string) $show['poster_path'])) ?>"
           alt="<?= Config::e((string) $show['title']) ?>" width="300" height="450" decoding="async">
    <?php else: ?>
      <span class="card-fallback" aria-hidden="true"><?= Config::e(mb_strtoupper(mb_substr((string) $show['title'], 0, 1))) ?></span>
    <?php endif; ?>
  </div>

  <div class="detail-body">
    <h1><?= Config::e((string) $show['title']) ?></h1>
    <p class="detail-meta">
      <?php if (!empty($show['release_year'])): ?><span><?= (int) $show['release_year'] ?></span><?php endif; ?>
      <?php if (!empty($show['seasons_count'])): ?><span><?= (int) $show['seasons_count'] ?> mavsum</span><?php endif; ?>
      <?php if (!empty($show['episodes_count'])): ?><span><?= (int) $show['episodes_count'] ?> qism</span><?php endif; ?>
      <span class="badge badge-<?= Config::e($level) ?>"><?= Config::e($label) ?></span>
    </p>

    <?php if (!empty($show['description'])): ?>
      <div class="prose">
        <p><?= Config::e((string) $show['description']) ?></p>
      </div>
    <?php endif; ?>

    <div class="episodes-list">
      <h2>Qismlar</h2>
      <?php $episodes = (int) ($show['episodes_count'] ?? 0); ?>
      <?php if ($episodes > 0): ?>
        <?php for ($i = 1; $i <= min($episodes, 12); $i++): ?>
          <div class="episode">
            <span class="episode-num"><?= $i ?></span>
            <span class="episode-title"><?= $i ?>-qism</span>
            <span class="muted">Tez kunda</span>
          </div>
        <?php endfor; ?>
      <?php else: ?>
        <p class="muted">Qismlar hali qo'shilmagan.</p>
      <?php endif; ?>
    </div>

    <div class="actions">
      <a class="btn btn-primary" href="<?= Config::e((string) Config::get('webapp_url')) ?>">
        Telegram orqali ochish
      </a>
      <a class="btn btn-ghost" href="<?= Config::e(Config::url('/series')) ?>">Boshqa seriallar</a>
    </div>
  </div>
</section>

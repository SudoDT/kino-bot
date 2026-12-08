<?php
/** @var int $code */
/** @var string $message */
use KinoBot\Core\Config;
?>
<section class="empty error-page">
  <p class="empty-icon"><?= (int) $code === 404 ? '🔍' : '⚠️' ?></p>
  <h1><?= (int) $code ?></h1>
  <h3><?= Config::e($message) ?></h3>
  <a class="btn btn-primary" href="<?= Config::e(Config::url('/')) ?>">Bosh sahifa</a>
</section>

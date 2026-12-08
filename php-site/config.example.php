<?php
/**
 * KinoBot — deployment configuration.
 *
 * Copy this file to config.php on the server and fill in real values.
 * config.php is git-ignored and must be chmod 600 (it holds the bot token).
 *
 * Secrets belong here or in environment variables — never in the views.
 */

declare(strict_types=1);

return [
    // --- app ---------------------------------------------------------
    'app_name' => 'KinoBot',
    'app_tagline' => 'Onlayn kino va seriallar',
    'env' => 'production',
    'debug' => false,
    'base_url' => 'https://site.example.com',
    'timezone' => 'Asia/Tashkent',
    'locale' => 'uz',
    'per_page' => 24,

    // --- MySQL (create a DB in ISPmanager, then fill these) ----------
    'db_dsn' => '',            // e.g. mysql:host=localhost;dbname=fakelogin_kino;charset=utf8mb4
    'db_user' => '',
    'db_pass' => '',

    // --- Telegram ----------------------------------------------------
    'bot_username' => 'kinobot_example_bot',
    'bot_token' => 'CHANGE_ME',            // required for initData validation
    'webapp_url' => 'https://site.example.com',
    'admin_telegram_ids' => [],            // immutable numeric ids
    'session_lifetime' => 86400,

    // --- security ----------------------------------------------------
    // 32+ random chars. Rotating it invalidates every token/session at once.
    // Generate: php -r "echo bin2hex(random_bytes(32));"
    'app_key' => 'CHANGE_ME_APP_KEY_MIN_32_CHARS',

    // Admin area second factor (bcrypt hash of the password, never plaintext).
    // Generate: php -r "echo password_hash('your-password', PASSWORD_BCRYPT, ['cost'=>12]);"
    'admin_password_hash' => 'CHANGE_ME',
    'admin_enabled' => true,
    'moderator_telegram_ids' => [],
    'owner_telegram_id' => 0,              // single id with OWNER rights

    // Sessions
    'session_idle_timeout' => 7200,        // 2 h without a request ends it
    'session_epoch' => 1,                  // bump to kill every live session

    // Audit trail + throttling
    'audit_enabled' => true,
    'trust_proxy' => false,                // true only behind a known proxy

    // --- logging -----------------------------------------------------
    // Every channel writes under one root; see app/Core/Logger.php.
    //   storage/logs/{app,http,auth,security,error,db,telegram,admin,cron,system}/
    'log_dir' => '',                       // '' = <root>/storage/logs
    'log_enabled' => true,
    'log_level' => 'info',                 // debug|info|notice|warning|error|critical
    'log_requests' => true,                // one access line per request

    // --- branding ----------------------------------------------------
    'support_url' => 'https://t.me/kinobot_support',
    'channel_url' => 'https://t.me/kinobot_kanal',
];

# Sanitised snapshot — what was removed

This repository is a **public, sanitised export** of a working KinoBot
installation. Before publication the source tree was audited byte by byte and
every real credential, host and personal identifier was replaced or deleted.

Nothing in this repository is a live secret. Nothing here can be used to reach,
log into, or interfere with any real deployment.

---

## 1. Credential classes that were removed

| Class | What it was | What remains in the tree |
| --- | --- | --- |
| SSH | host, user, password | `vps.example.com`, `fakelogin`, `fakeparol` |
| PostgreSQL | database user and password | `kinobot:CHANGE_ME@127.0.0.1` |
| Redis | `requirepass` value | `redis://:CHANGE_ME@127.0.0.1:6379/0` |
| Hosting panel | URL, login, password | `panel.example.com`, `fakelogin`, `fakeparol` |
| FTP | host, user, password | `192.0.2.20`, `fakelogin`, `fakeparol` |
| Telegram bot | bot token, bot id, username | `123456789:FAKE_BOT_TOKEN_REPLACE_WITH_YOUR_OWN` |
| JWT signing | `SECRET_KEY` | `FAKE_SECRET_KEY_REPLACE_WITH_OUTPUT_OF_GEN_SECRETS_…` |
| Fernet | `FERNET_KEY` | `FAKE_FERNET_KEY_REPLACE_ME_…` |
| Media signing | `MEDIA_SIGNING_KEY` | `FAKE_MEDIA_SIGNING_KEY_REPLACE_ME_…` |
| Link signing | `LINK_SIGNING_KEY` | `FAKE_LINK_SIGNING_KEY_REPLACE_ME_…` |
| Bot API shared secret | `BOT_API_SECRET` | `FAKE_BOT_API_SECRET_REPLACE_ME_…` |
| PHP app key | 64-hex `app_key` | 64 zeroes |
| Admin passwords | backend + PHP step-up | `fakeparol` |
| Public IPs | VPS and FTP host | `192.0.2.10`, `192.0.2.20` (RFC 5737) |
| Container id | Docker hostname | `0123456789ab` |

**Placeholder vocabulary** — if you see one of these, it is deliberate:

```

---

## 2. Files that were **deleted**, not redacted

These existed in the source tree but are bound to one specific hosting account
or contain live operator data. Keeping a redacted copy would add noise without
adding value, so they were removed entirely.

### Credential documents
- `CREDENTIALS.md` — a single table listing every server, database, panel and
  FTP password for the installation.
- `.env` — the live configuration file.
- `php-site/.deploy/secrets.json` — deployment-time PHP `app_key`.
- `AUDIT_REPORT.md`, `docs/php-site-report.md` — audit write-ups that quoted
  real hostnames and IP addresses inline.

### Hosting-panel automation (19 files under `scripts/`)
`isp.py`, `panel_auth.py`, `panel_capabilities.py`, `panel_create_file.py`,
`panel_create_file2.py`, `panel_docroot.py`, `panel_find_php_func.py`,
`panel_ftp.py`, `panel_inventory.py`, `panel_new_file.py`,
`panel_php_switch.py`, `panel_php_upload.py`, `panel_read_file.py`,
`panel_set_php83.py`, `panel_upload_link.py`, `panel_upload_probe.py`,
`panel_upload_probe2.py`, `panel_write_file.py`, `probe_panel.py`.

### PHP deployment / verification one-offs (24 files under `scripts/`)
`php_audit_reset.py`, `php_auth_tests.py`, `php_backup.py`, `php_check.py`,
`php_deploy.py`, `php_design_check.py`, `php_design_live.py`, `php_diag.py`,
`php_ftp.py`, `php_ftp_map.py`, `php_headers.py`, `php_lint_host.py`,
`php_live_check.py`, `php_logs_check.py`, `php_logs_tidy.py`,
`php_logs_tree.py`, `php_probe.py`, `php_probe2.py`, `php_purge.py`,
`php_push.py`, `php_security_tests.py`, `php_smoke.py`, `php_trace.py`,
`php_verify.py`.

### SSH / remote runners (6 files)
`ssh_do.py`, `ssh_run.py`, `ssh_script.py`, `ssh_upload_text.py`,
`deploy_remote.py`, `upload_chunked.py`.

### Server fix-up shell scripts (11 files)
`diag_bot.sh`, `diag_urls.sh`, `fix_supervisor.sh`, `fix_supervisor2.sh`,
`fix_webapp_url.sh`, `update_webapp_url.sh`, `verify_bot_flow.sh`,
`verify_start_button.sh`, `verify_start_live.sh`, `verify_system.sh`,
`verify_webapp.sh`.

### Operator scratch data

---

## 3. How the sanitisation was verified

Two independent passes were run against the exported tree.

| Pass | Literal secrets | Regex patterns | Result |
| --- | ---: | ---: | --- |
| Before | 680 hits across 99 files | bot tokens, PEM headers, `user:pass@`, 64-hex | — |
| After | **0** | only RFC 5737 / RFC 2606 test values | clean |

The only addresses that survive are the ones the test suite itself asserts on
(`203.0.113.5`, `198.51.100.9`, `8.8.8.8`, `169.254.169.254`) — documentation
and smoke-test values, not infrastructure.

Verify it yourself:

```bash
# placeholders only — a high number here is expected and correct
git grep -c -inE "fakeparol|fakelogin|FAKE_" | head

# no real infrastructure should survive: only *.example.com / RFC 5737 IPs
git grep -inE "\.(ru|uz|cfd)/|:\d{9,10}:[A-Za-z0-9_-]{30,}" || echo "clean"
```

Replacement was done byte-for-byte on the raw file (no decode/re-encode), so
UTF-8 and CRLF did not change.

---

## 4. Two modules were recovered from the server snapshot

The developer working copy was **incomplete**: `backend/app/api/v1/__init__.py`
imports two modules that were not present on disk, so `pytest` could not even
collect the suite (`ImportError: cannot import name 'admin_studio'`).

Both files were recovered from the server backup and then sanitised like
everything else:

- `backend/app/api/v1/admin_studio.py` — media upload, transcoding,
  series/seasons/episodes, ads, mandatory channels.
- `backend/app/core/upload_guard.py` — MIME and size validation for uploads.

After adding them, an import audit confirmed the tree is complete:

```
PRESENT MODULES = 82
MISSING MODULES = 0
```

---

## 5. Honest note about the test suite

The recovered tree is complete enough to run the tests. Measured locally:

```bash
python -m pytest tests/          # 214 passed, 6 failed
```

The six failures are **pre-existing configuration/test drift**, not artefacts of
sanitisation. They reproduce identically before and after the credential
replacement, and they concern runtime defaults:

| Failing test | Cause |
| --- | --- |
| `test_expired_auth_date_rejected[301/600/3600]` | the test expects a 300 s freshness window; `DEFAULT_MAX_AGE_SECONDS` is 3600 s |
| `test_ttl_is_bounded` | same constant mismatch (`init_data_ttl` returns 3301, test expects 1) |
| `test_telegram_auth_sets_httponly_refresh_cookie` | test expects `SameSite=strict`; the code emits `lax` over plain HTTP |
| `test_admin_login_and_stats` | `/admin/stats` returns `403` for the seeded admin role |

Narrowing `TELEGRAM_INITDATA_MAX_AGE` (for example to `300`) makes the first
four pass; the last two require a role/`SameSite` decision. They are documented
here rather than hidden.

---

## 6. If you deploy this

**Nothing in this repository is usable as-is.** You must supply your own:

1. `BOT_TOKEN` from [@BotFather](https://t.me/BotFather)
2. `SECRET_KEY`, `FERNET_KEY`, `LINK_SIGNING_KEY`, `MEDIA_SIGNING_KEY` from
   `python scripts/gen_secrets.py`
3. `DATABASE_URL` and `REDIS_URL` pointing at your own services
4. `FIRST_ADMIN_EMAIL` / `FIRST_ADMIN_PASSWORD` for the first seed

See [`SECURITY.md`](SECURITY.md) for the full operating checklist.

- All `*.txt` probe dumps at the repository root (`diag*.txt`, `pchk*.txt`,
  `pdep*.txt`, `ftp*.txt`, `panel_*.log`, `ssh_out.log`, …)
- `panel_inventory/` — 47 JSON files captured from the hosting panel API,
  containing panel URLs, account names and file paths.
- `backups/` — four dated full snapshots of the PHP site.
- `backend/kinobot.db`, `-shm`, `-wal` — the working SQLite database.
- `storage/` — uploaded media and payment receipts (real user data).
- `.env.bak.*` — six historical environment files.

In total 74 files and 2 directories were removed.

fakelogin        fakeparol        CHANGE_ME
FAKE_*_REPLACE_ME                 *.example.com
192.0.2.0/24     198.51.100.0/24  203.0.113.0/24
```

The `fakelogin` / `fakeparol` strings are used verbatim so that a reader cannot
mistake them for a redacted-but-recoverable value. `192.0.2.0/24`,
`198.51.100.0/24` and `203.0.113.0/24` are the address ranges reserved by
RFC 5737 for documentation; they are not routable.

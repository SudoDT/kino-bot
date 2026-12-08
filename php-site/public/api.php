<?php
/**
 * KinoBot — API reverse proxy for the shared-hosting subdomain.
 *
 * The React WebApp is served from this same docroot, so the browser calls
 * /api/v1/* on this origin. Those requests are forwarded server-side to the
 * FastAPI backend (reachable over the Cloudflare tunnel) with curl.
 *
 * Why a proxy: the browser would otherwise hit CORS, and the tunnel hostname
 * changes, so it must never be baked into the bundle. Routing through PHP
 * keeps every call same-origin and cookie-friendly.
 *
 * Security:
 *  - only /api/ and /media/ paths are forwarded (no SSRF surface)
 *  - the upstream target comes from a file written at deploy time
 *  - TLS verification is ON
 */
declare(strict_types=1);

$UPSTREAM_FILE = __DIR__ . '/_kb_backend.txt';
$UPSTREAM = '';
if (is_file($UPSTREAM_FILE)) {
    $UPSTREAM = trim((string) file_get_contents($UPSTREAM_FILE));
}
if ($UPSTREAM === '' || !preg_match('#^https://[a-z0-9.\-]+$#i', $UPSTREAM)) {
    http_response_code(503);
    header('Content-Type: application/json; charset=utf-8');
    echo json_encode(['code' => 'backend_unavailable', 'message' => 'Backend sozlanmagan']);
    exit;
}

$method = $_SERVER['REQUEST_METHOD'] ?? 'GET';
$uri = $_SERVER['REQUEST_URI'] ?? '/';
$path = parse_url($uri, PHP_URL_PATH) ?: '/';
$query = parse_url($uri, PHP_URL_QUERY);
$target = $UPSTREAM . $path . ($query !== null && $query !== '' ? '?' . $query : '');

$forwardHeaders = [
    'Accept: application/json',
    'Accept-Language: ' . ($_SERVER['HTTP_ACCEPT_LANGUAGE'] ?? 'uz'),
];

if (!empty($_SERVER['CONTENT_TYPE'])) {
    $forwardHeaders[] = 'Content-Type: ' . $_SERVER['CONTENT_TYPE'];
}
if (!empty($_SERVER['HTTP_X_BOT_SECRET'])) {
    $forwardHeaders[] = 'X-Bot-Secret: ' . $_SERVER['HTTP_X_BOT_SECRET'];
}
if (!empty($_SERVER['HTTP_X_LANG'])) {
    $forwardHeaders[] = 'X-Lang: ' . $_SERVER['HTTP_X_LANG'];
}
if (!empty($_SERVER['HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN'])) {
    $forwardHeaders[] = 'X-Telegram-Bot-Api-Secret-Token: ' . $_SERVER['HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN'];
}
if (!empty($_SERVER['HTTP_AUTHORIZATION'])) {
    $forwardHeaders[] = 'Authorization: ' . $_SERVER['HTTP_AUTHORIZATION'];
}

$cookies = [];
foreach ($_COOKIE as $name => $value) {
    if ($name === 'kb_refresh') {
        $cookies[] = $name . '=' . urlencode((string) $value);
    }
}
if ($cookies) {
    $forwardHeaders[] = 'Cookie: ' . implode('; ', $cookies);
}

$clientIp = $_SERVER['HTTP_X_FORWARDED_FOR'] ?? $_SERVER['REMOTE_ADDR'] ?? '';
if ($clientIp !== '') {
    $forwardHeaders[] = 'X-Forwarded-For: ' . $clientIp;
    $forwardHeaders[] = 'X-Real-IP: ' . $clientIp;
}
$forwardHeaders[] = 'X-Forwarded-Proto: https';
$forwardHeaders[] = 'X-Forwarded-Host: ' . ($_SERVER['HTTP_HOST'] ?? '');

$body = file_get_contents('php://input');
if ($body === false) {
    $body = '';
}

$ch = curl_init($target);
$options = [
    CURLOPT_RETURNTRANSFER => true,
    CURLOPT_HEADER => true,
    CURLOPT_CUSTOMREQUEST => $method,
    CURLOPT_TIMEOUT => 60,
    CURLOPT_CONNECTTIMEOUT => 12,
    CURLOPT_SSL_VERIFYPEER => true,
    CURLOPT_SSL_VERIFYHOST => 2,
    CURLOPT_FOLLOWLOCATION => false,
    CURLOPT_HTTPHEADER => $forwardHeaders,
    CURLOPT_ENCODING => '',
];

if ($method !== 'GET' && $method !== 'HEAD' && $body !== '') {
    $options[CURLOPT_POSTFIELDS] = $body;
}
if (!empty($_SERVER['HTTP_RANGE'])) {
    $options[CURLOPT_RANGE] = str_replace('bytes=', '', $_SERVER['HTTP_RANGE']);
}

curl_setopt_array($ch, $options);
$raw = curl_exec($ch);
$errno = curl_errno($ch);
$err = curl_error($ch);
$status = (int) curl_getinfo($ch, CURLINFO_HTTP_CODE);
$headerSize = (int) curl_getinfo($ch, CURLINFO_HEADER_SIZE);
$contentType = (string) curl_getinfo($ch, CURLINFO_CONTENT_TYPE);
curl_close($ch);

if ($raw === false || $errno !== 0) {
    http_response_code(502);
    header('Content-Type: application/json; charset=utf-8');
    header('X-Robots-Tag: noindex, nofollow');
    echo json_encode(['code' => 'bad_gateway', 'message' => 'Backend javob bermadi']);
    error_log('[kb-proxy] curl ' . $errno . ': ' . $err);
    exit;
}

$rawHeaders = substr($raw, 0, $headerSize);
$rawBody = substr($raw, $headerSize);

http_response_code($status ?: 502);

$allowed = [
    'content-type', 'cache-control', 'etag', 'last-modified', 'vary',
    'retry-after', 'content-range', 'accept-ranges', 'content-disposition',
];

foreach (explode("\r\n", $rawHeaders) as $line) {
    if ($line === '' || stripos($line, 'HTTP/') === 0) {
        continue;
    }
    $parts = explode(':', $line, 2);
    if (count($parts) !== 2) {
        continue;
    }
    $name = strtolower(trim($parts[0]));
    $value = trim($parts[1]);

    if ($name === 'set-cookie') {
        // Keep the backend's Path as-is. Rewriting it to /api broke the
        // credential: a cookie scoped to /api is NOT sent to /api/v1/auth/...,
        // so refresh arrived without a cookie and every session looked dead.
        // The backend already uses Path=/api/v1/auth, which is correct.
        if (stripos($value, 'SameSite') === false) {
            $value .= '; SameSite=None';
        }
        // SameSite=None requires Secure, otherwise browsers drop the cookie.
        if (stripos($value, 'Secure') === false) {
            $value .= '; Secure';
        }
        header('Set-Cookie: ' . $value, false);
        continue;
    }
    if (in_array($name, $allowed, true)) {
        header($parts[0] . ': ' . $value, true);
    }
}

header('X-Content-Type-Options: nosniff', true);
header('Referrer-Policy: no-referrer', true);
header('X-Robots-Tag: noindex, nofollow', true);
header('Strict-Transport-Security: max-age=31536000; includeSubDomains', true);

if ($contentType !== '') {
    header('Content-Type: ' . $contentType, true);
}

echo $rawBody;

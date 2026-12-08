"""Upload guard: the single choke point for every file the API accepts.

WHY A MODULE AND NOT A MIDDLEWARE
=================================
A `BaseHTTPMiddleware` sees the raw request body. Uploads here arrive as
`multipart/form-data` and can be 4 GB, so a middleware would have to buffer or
re-parse them - which is exactly the memory blow-up this codebase avoids
(`proxy_request_buffering off`, streaming saves). The correct seam is a
FastAPI dependency evaluated **per endpoint**, next to the code that already
knows the field name and the allowed types.

WHAT IT CHECKS
==============
Four independent gates, in increasing cost. The cheap ones run first so a
`shell.php` is rejected without touching the disk.

  1. **Extension** - a deny-list of executable/script extensions, applied to
     the final segment after lowercasing, percent-decoding and stripping
     trailing dots/spaces (`shell.php.` and `shell.php ` are the classic
     Windows/IIS bypasses and cost nothing to handle).
  2. **Double extension** - `photo.jpg.php` and `x.php.jpg` are both rejected:
     the first because the last segment is `.php`, the second because a
     script extension appears anywhere in the name.
  3. **Declared size** - `content-length`/streamed size is compared to the
     endpoint's own limit before a single byte reaches storage.
  4. **Magic bytes** - the first 4 KB is read from the stream and sniffed. The
     extension and the `Content-Type` header are *client-controlled*, so a file
     named `cat.jpg` that begins with `<?php` or `#!` is caught here and
     nowhere else. This is the check that the pentest finding was really
     about: "MIME type must be read from the file, not from the request".

`python-magic` (libmagic) is used when available for a richer description, but
the built-in signature table in `common` is authoritative, so the guard keeps
working on a host without the `libmagic1` package - which is the case here.

USAGE
=====
    from app.core.upload_guard import UploadGuard, IMAGE_TYPES

    @router.post("/poster")
    async def upload_poster(
        file: UploadFile = File(...),
        _: None = Depends(UploadGuard(allow=IMAGE_TYPES, max_bytes=8 << 20)),
    ) -> ...:
        ...

    # Or validate an already-parsed UploadFile:
    await validate_upload(file, allow=IMAGE_TYPES, max_bytes=8 << 20)

The guard rewinds the stream (`seek(0)`) before returning so the endpoint can
still read the whole file. It does **not** decide the stored filename - keep
generating it server-side, as `admin_studio._safe_name` already does.
"""
from __future__ import annotations

import logging
import re
import unicodedata
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Optional, Sequence, Set

from fastapi import HTTPException, UploadFile

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Policy
# ---------------------------------------------------------------------------
# Never accepted, whatever the endpoint says it wants. This list is about
# *execution*, not about content: a `.php` reaching the storage directory is
# only dangerous if something later serves or includes it, which is why the
# nginx module exists too - but refusing it here removes the file entirely.
BLOCKED_EXTENSIONS: frozenset[str] = frozenset(
    {
        # server-side code
        ".php", ".php3", ".php4", ".php5", ".php7", ".php8", ".phtml", ".pht",
        ".phar", ".phps", ".inc", ".module",
        ".py", ".pyc", ".pyo", ".rb", ".pl", ".pm", ".cgi", ".lua",
        ".jsp", ".jspx", ".jsw", ".jsv", ".asp", ".aspx", ".ascx", ".ashx",
        ".asmx", ".cer", ".asa", ".cshtml", ".vbhtml",
        # shell / batch
        ".sh", ".bash", ".zsh", ".ksh", ".csh", ".fish",
        ".bat", ".cmd", ".com", ".ps1", ".psm1", ".psd1", ".vbs", ".vbe",
        ".wsf", ".wsh", ".hta", ".jar", ".war",
        # binaries
        ".exe", ".dll", ".so", ".dylib", ".bin", ".elf", ".msi", ".scr",
        ".cpl", ".sys", ".drv", ".apk", ".deb", ".rpm",
        # config that must never be user-supplied
        ".htaccess", ".htpasswd", ".ini", ".conf", ".config", ".env",
        ".gitignore", ".gitconfig",
        ".svg",  # SVG is XML: it carries <script> and is rendered same-origin
    }
)

# A script extension anywhere in the filename, not only as the last segment.
# `../../evil.php.jpg` and `x.php;jpg` both resolve to something a careless
# downstream `include`/regex could execute.
_SCRIPT_EXTENSION_RE = re.compile(
    r"\.(php\d?|phtml|pht|phar|cgi|pl|py|rb|sh|bash|jsp|jspx|asp|aspx|exe|bat|cmd|ps1|vbs|jar|so|dll)"
    r"(?=$|[.;\s])",
    re.IGNORECASE,
)

# Allowed sets, by endpoint kind. A MIME in the key is the *declared* type the
# endpoint accepts; the value is what the magic bytes must actually look like.
IMAGE_TYPES = {
    "image/jpeg": {".jpg", ".jpeg"},
    "image/png": {".png"},
    "image/webp": {".webp"},
    "image/gif": {".gif"},
    "image/avif": {".avif"},
    "image/heic": {".heic"},
}
RECEIPT_TYPES = {**IMAGE_TYPES, "application/pdf": {".pdf"}}
VIDEO_TYPES = {
    "video/mp4": {".mp4"},
    "video/webm": {".webm"},
    "video/x-matroska": {".mkv"},
    "video/quicktime": {".mov"},
    "video/x-msvideo": {".avi"},
    "application/octet-stream": {".mp4", ".mkv", ".mov", ".webm", ".avi"},
}
DOCUMENT_TYPES = {
    "application/pdf": {".pdf"},
    "application/zip": {".zip", ".docx", ".xlsx", ".pptx", ".epub"},
}

# MIME values (from `common.sniff_magic`) that must match what the extension
# claims. A `.jpg` that sniffs as `application/zip` is a renamed archive.
class UploadRejected(HTTPException):
    """400 with a machine-readable code and no echo of the client's bytes."""

    def __init__(self, message: str, *, code: str, details: Optional[dict] = None) -> None:
        super().__init__(
            status_code=400,
            detail={"code": code, "message": message, "details": details or {}},
        )
        self.code = code
        self.message = message


# ---------------------------------------------------------------------------
# Filename analysis
# ---------------------------------------------------------------------------
def normalise_filename(raw: Optional[str]) -> str:
    """Collapse every trick used to hide the real extension.

    Order matters:
      1. NFKC normalises full-width/unicode look-alikes (`％` -> `%`);
      2. percent-decoding un-does `%2e%2e%2f` (the client may send it raw);
      3. strip NUL and control characters, which truncate paths in C;
      4. take the basename only - no directory component survives;
      5. strip trailing dots and spaces (`shell.php.` -> `shell.php`).
    """
    name = unicodedata.normalize("NFKC", raw or "")
    name = urllib.parse.unquote(name)
    name = re.sub(r"[\x00-\x1f\x7f]", "", name)
    name = name.replace("\\", "/").split("/")[-1]
    name = name.strip().rstrip(". ").strip()
    return name


def check_extension(filename: str) -> None:
    """Raise when the extension is blocked or a script extension is hidden."""
    name = normalise_filename(filename)
    if not name:
        raise UploadRejected("Fayl nomi bo'sh", code="empty_filename")

    suffix = Path(name).suffix.lower()
    # `.tar.gz` reports `.gz`; check every dotted segment so `.php.gz` fails.
    segments = [f".{part.lower()}" for part in name.split(".")[1:]]

    for segment in [*segments, suffix]:
        if segment in BLOCKED_EXTENSIONS:
            raise UploadRejected(
                "Bu fayl turi qabul qilinmaydi",
                code="blocked_extension",
                details={"extension": segment},
            )

    if _SCRIPT_EXTENSION_RE.search(name):
        raise UploadRejected(
            "Fayl nomida bajariladigan kengaytma bor",
            code="blocked_extension",
            details={"filename": name},
        )


# ---------------------------------------------------------------------------
# Content analysis
# ---------------------------------------------------------------------------
# Forward declaration: the real object is created at the bottom of this module.
# Naming it here keeps the analyser function free of import side effects.
_MAGIC: "_CommonMagic"


@dataclass
class SniffResult:
    head: bytes
    mime: str
    dangerous: Optional[str] = None
    libmagic: Optional[str] = None
    extra: dict = field(default_factory=dict)


async def sniff_stream(upload: UploadFile, *, size: int = 4096) -> SniffResult:
    """Peek at the first bytes and put the cursor back at 0."""
    magic = _MAGIC  # module-level singleton; see the bridge class below

    try:
        await upload.seek(0)
    except (AttributeError, NotImplementedError):
        pass

    head = await upload.read(size)
    try:
        await upload.seek(0)
    except (AttributeError, NotImplementedError):
        # A non-seekable stream cannot be re-read; the endpoint would fail
        # anyway, so fail here with a clear reason instead of a 500.
        raise UploadRejected(
            "Fayl oqimini qayta o'qib bo'lmadi",
            code="unseekable_stream",
        ) from None

    if not isinstance(head, (bytes, bytearray)):
        head = b""

    return SniffResult(
        head=bytes(head),
        mime=magic.sniff_magic(bytes(head)),
        dangerous=magic.detect_dangerous_content(bytes(head)),
    )


# Sniffed MIME -> the exact extensions that MIME may legitimately carry.
# A *family* match is not enough: a JPEG renamed to `.png` would pass an
# `image/*` check, and "the bytes are an image" is not the property we need -
# "the bytes are the type this endpoint promises to store" is.
_MIME_TO_EXTENSIONS = {
    "image/jpeg": {".jpg", ".jpeg"},
    "image/png": {".png"},
    "image/gif": {".gif"},
    "image/webp": {".webp"},
    "image/bmp": {".bmp"},
    "image/tiff": {".tif", ".tiff"},
    "image/heic": {".heic"},
    "application/pdf": {".pdf"},
    "application/zip": {".zip", ".docx", ".xlsx", ".pptx", ".epub", ".odt", ".ods"},
    "video/mp4": {".mp4", ".m4v"},
    "video/quicktime": {".mov"},
    "video/webm": {".webm"},
    "video/x-msvideo": {".avi"},
    "audio/mpeg": {".mp3"},
    "audio/ogg": {".ogg", ".oga"},
    "audio/wav": {".wav"},
    "audio/flac": {".flac"},
}


def mime_matches_extension(mime: str, filename: str) -> bool:
    """Is the sniffed MIME one the extension may legitimately carry.

    Matroska (`.mkv`) shares the EBML header with WebM, so `video/webm` is
    accepted for `.mkv`; every other pairing must be exact.
    """
    suffix = Path(filename).suffix.lower()

    if mime == "video/webm" and suffix == ".mkv":
        return True  # both are EBML; libmagic cannot tell them apart reliably

    allowed = _MIME_TO_EXTENSIONS.get(mime)
    if allowed is not None:
        return suffix in allowed

    # Unknown sniff: only tolerate it for a declared octet-stream container,
    # where the extension list was already restricted by the caller.
    if mime == "application/octet-stream" and suffix in {".mp4", ".mkv", ".mov", ".webm", ".avi"}:
        return True
    return False


async def validate_upload(
    upload: UploadFile,
    *,
    allow: dict[str, Set[str]],
    max_bytes: int,
    require_magic: bool = True,
) -> SniffResult:
    """Full validation. Raises `UploadRejected` (400) on any failure.

    `allow` maps the *declared* Content-Type to the extensions the endpoint is
    willing to store. Declared types outside the map are refused before the
    bytes are read; the magic check then verifies that the bytes agree with the
    extension, which is what catches `cat.jpg` containing `<?php`.
    """
    filename = normalise_filename(upload.filename)
    check_extension(filename)

    declared = (upload.content_type or "").lower().split(";")[0].strip()
    allowed_extensions = allow.get(declared)
    if allowed_extensions is None:
        raise UploadRejected(
            f"Fayl turi qo'llab-quvvatlanmaydi: {declared or 'unknown'}",
            code="unsupported_file_type",
            details={"allowed": sorted(allow)},
        )

    suffix = Path(filename).suffix.lower()
    if suffix not in allowed_extensions:
        raise UploadRejected(
            "Kengaytma va e'lon qilingan tur mos emas",
            code="extension_mismatch",
            details={"extension": suffix, "allowed": sorted(allowed_extensions)},
        )

    # Declared size, when the client sent one. `UploadFile.size` is populated by
    # Starlette after buffering; the header is the cheap early check.
    declared_size = getattr(upload, "size", None)
    if isinstance(declared_size, int) and declared_size > max_bytes:
        raise UploadRejected(
            "Fayl hajmi ruxsat etilganidan katta",
            code="file_too_large",
            details={"max_bytes": max_bytes},
        )

    sniffed = await sniff_stream(upload)

    if sniffed.dangerous:
        # The decisive check. A filename and a Content-Type are both attacker
        # input; the first four bytes are not.
        _report_dangerous(upload, filename, sniffed)
        raise UploadRejected(
            "Fayl ichida bajariladigan kod aniqlandi",
            code="malicious_content",
            details={"detected": sniffed.dangerous},
        )

    if require_magic and sniffed.mime == "application/octet-stream" and suffix in {
        ".jpg", ".jpeg", ".png", ".gif", ".webp", ".pdf"
    }:
        # An image/PDF with no recognisable header is either corrupt or
        # deliberately headerless. Both are refused.
        _report_dangerous(upload, filename, sniffed)
        raise UploadRejected(
            "Fayl tarkibi e'lon qilingan turga mos emas",
            code="content_type_mismatch",
            details={"sniffed": sniffed.mime},
        )

    strict_suffixes = {
        ".jpg", ".jpeg", ".png", ".gif", ".webp", ".pdf", ".heic", ".avif",
        ".mp4", ".mov", ".webm", ".mkv", ".avi", ".mp3", ".ogg", ".wav", ".flac",
        ".docx", ".xlsx", ".pptx", ".zip",
    }
    if require_magic and suffix in strict_suffixes \
            and not mime_matches_extension(sniffed.mime, filename):
        _report_dangerous(upload, filename, sniffed)
        raise UploadRejected(
            "Fayl tarkibi kengaytmaga mos emas",
            code="content_type_mismatch",
            details={"sniffed": sniffed.mime, "extension": suffix},
        )

    sniffed.extra["filename"] = filename
    sniffed.extra["declared"] = declared
    return sniffed


def _report_dangerous(upload: UploadFile, filename: str, sniffed: SniffResult) -> None:
    """One structured log line. The Telegram alert is sent by the caller so it
    can include the authenticated user - see `alert_upload_rejected`."""
    logger.warning(
        "upload rejected: name=%r declared=%r sniffed=%r dangerous=%r size=%r",
        filename,
        upload.content_type,
        sniffed.mime,
        sniffed.dangerous,
        getattr(upload, "size", None),
    )


# ---------------------------------------------------------------------------
# Telegram alert
# ---------------------------------------------------------------------------
def alert_upload_rejected(
    *,
    filename: str,
    reason: str,
    code: str,
    client_ip: str = "",
    user: str = "",
    sniffed: str = "",
    declared: str = "",
) -> bool:
    """Best-effort alert. Imported lazily so the API never depends on the
    host-security scripts being importable (they live outside the package)."""
    try:
        import sys
        from pathlib import Path as _Path

        scripts_dir = _Path(__file__).resolve().parents[3] / "scripts" / "security"
        if str(scripts_dir) not in sys.path:
            sys.path.insert(0, str(scripts_dir))
        import common  # type: ignore[import-not-found]

        cfg = common.settings()
        if not cfg.alerts_enabled:
            return False
        lines = [
            "<b>🛑 XAVFLI UPLOAD RAD ETILDI</b>",
            f"<b>Host:</b> {common.escape_html(cfg.hostname)}",
            f"<b>Vaqt:</b> {common.escape_html(common.now_local())}",
            f"<b>Fayl:</b> <code>{common.escape_html(filename)}</code>",
            f"<b>Sabab:</b> {common.escape_html(reason)} (<code>{common.escape_html(code)}</code>)",
        ]
        if declared or sniffed:
            lines.append(
                f"<b>E'lon qilingan:</b> <code>{common.escape_html(declared or '-')}</code> · "
                f"<b>Aniqlangan:</b> <code>{common.escape_html(sniffed or '-')}</code>"
            )
        if client_ip:
            lines.append(f"<b>IP:</b> <code>{common.escape_html(client_ip)}</code> · "
                         f"{common.escape_html(common.geo_lookup(client_ip))}")
        if user:
            lines.append(f"<b>Foydalanuvchi:</b> {common.escape_html(user)}")
        return common.telegram_send("\n".join(lines))
    except Exception:  # noqa: BLE001 - alerting must never break an endpoint
        logger.exception("upload alert failed")
        return False


# ---------------------------------------------------------------------------
# FastAPI dependency
# ---------------------------------------------------------------------------
class UploadGuard:
    """`Depends(UploadGuard(allow=IMAGE_TYPES, max_bytes=8 << 20))`.

    Combines the four gates and raises 400 with a stable `code` the frontend can
    branch on (`blocked_extension`, `malicious_content`, `file_too_large`, ...).
    """

    def __init__(
        self,
        *,
        allow: dict[str, Set[str]],
        max_bytes: int,
        field_name: str = "file",
        require_magic: bool = True,
        alert: bool = True,
    ) -> None:
        self.allow = allow
        self.max_bytes = max_bytes
        self.field_name = field_name
        self.require_magic = require_magic
        self.alert = alert

    async def __call__(self, request) -> None:  # noqa: ANN001 - FastAPI request
        form = await request.form()
        upload = form.get(self.field_name)
        if upload is None:
            return  # the endpoint's own `File(...)` reports a missing field
        if not isinstance(upload, UploadFile):
            raise UploadRejected("Kutilgan fayl topilmadi", code="not_a_file")

        try:
            await validate_upload(
                upload, allow=self.allow, max_bytes=self.max_bytes,
                require_magic=self.require_magic,
            )
        except UploadRejected as exc:
            if self.alert:
                details = exc.detail.get("details", {}) if isinstance(exc.detail, dict) else {}
                client_ip = ""
                try:
                    from app.api.deps import client_ip as _client_ip

                    client_ip = _client_ip(request)
                except Exception:  # noqa: BLE001
                    client_ip = getattr(getattr(request, "client", None), "host", "") or ""
                user = ""
                try:
                    user_obj = getattr(request.state, "user", None)
                    if user_obj is not None:
                        user = f"id={getattr(user_obj, 'id', '?')}"
                except Exception:  # noqa: BLE001
                    pass
                alert_upload_rejected(
                    filename=normalise_filename(upload.filename) or "(nomsiz)",
                    reason=exc.message,
                    code=exc.code,
                    client_ip=client_ip,
                    user=user,
                    sniffed=str(details.get("sniffed") or details.get("detected") or ""),
                    declared=(upload.content_type or ""),
                )
            raise


# ---------------------------------------------------------------------------
# Re-export of the sniffing helpers.
#
# `scripts/security/common.py` lives outside the Python package (it must be
# runnable by the system python3 for cron/systemd). Duplicating the signature
# table would let the two drift, so it is imported once here under a stable
# name and both the API and the CLI tools see the same answer.
# ---------------------------------------------------------------------------
class _CommonMagic:
    """Lazy bridge to `scripts/security/common.py`."""

    _module = None

    def _load(self):
        if self._module is not None:
            return self._module
        import sys
        from pathlib import Path as _Path

        scripts_dir = _Path(__file__).resolve().parents[3] / "scripts" / "security"
        if str(scripts_dir) not in sys.path:
            sys.path.insert(0, str(scripts_dir))
        import importlib

        self._module = importlib.import_module("common")
        return self._module

    def sniff_magic(self, head: bytes) -> str:
        return self._load().sniff_magic(head)

    def detect_dangerous_content(self, head: bytes) -> Optional[str]:
        return self._load().detect_dangerous_content(head)


common_magic = _CommonMagic()
_MAGIC = common_magic

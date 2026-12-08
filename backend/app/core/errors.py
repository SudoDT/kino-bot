"""Uniform application errors rendered as JSON by FastAPI handlers."""
from __future__ import annotations

from typing import Any, Dict, Optional


class AppError(Exception):
    status_code = 400
    code = "bad_request"
    message = "So'rov noto'g'ri"

    def __init__(
        self,
        message: Optional[str] = None,
        *,
        code: Optional[str] = None,
        status_code: Optional[int] = None,
        details: Optional[Dict[str, Any]] = None,
    ) -> None:
        self.message = message or self.message
        self.code = code or self.code
        self.status_code = status_code or self.status_code
        self.details = details or {}
        super().__init__(self.message)

    def to_payload(self) -> Dict[str, Any]:
        payload: Dict[str, Any] = {"code": self.code, "message": self.message}
        if self.details:
            payload["details"] = self.details
        return payload


class ValidationError(AppError):
    status_code = 422
    code = "validation_error"
    message = "Ma'lumotlar to'liq emas yoki xato"


class UnauthorizedError(AppError):
    status_code = 401
    code = "unauthorized"
    message = "Avtorizatsiya talab qilinadi"


class ForbiddenError(AppError):
    status_code = 403
    code = "forbidden"
    message = "Ruxsat yo'q"


class NotFoundError(AppError):
    status_code = 404
    code = "not_found"
    message = "Topilmadi"


class ConflictError(AppError):
    status_code = 409
    code = "conflict"
    message = "Bunday ma'lumot allaqachon mavjud"


class RateLimitError(AppError):
    status_code = 429
    code = "rate_limited"
    message = "Juda ko'p so'rov. Birozdan so'ng qayta urinib ko'ring"


class PaymentError(AppError):
    status_code = 402
    code = "payment_required"
    message = "To'lov talab qilinadi"


class DeviceLimitError(AppError):
    status_code = 409
    code = "device_limit_reached"
    message = "Qurilmalar limiti tugagan. Boshqa qurilmani o'chiring."

    def __init__(self, limit: int, active: int, sessions: list | None = None) -> None:
        super().__init__(
            details={"limit": limit, "active": active, "sessions": sessions or []},
        )

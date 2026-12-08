"""Authentication and user schemas."""
from __future__ import annotations

from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator

from app.schemas.common import ORMModel


class RegisterRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    full_name: Optional[str] = Field(default=None, max_length=150)
    phone: Optional[str] = Field(default=None, max_length=32)
    language: str = Field(default="uz", pattern="^(uz|ru)$")
    referral_code: Optional[str] = Field(default=None, max_length=16)
    device_name: Optional[str] = Field(default=None, max_length=120)

    @field_validator("full_name", "phone", "referral_code")
    @classmethod
    def _strip(cls, value: Optional[str]) -> Optional[str]:
        return value.strip() if isinstance(value, str) and value.strip() else None


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)
    device_name: Optional[str] = Field(default=None, max_length=120)
    device_type: Optional[str] = Field(default=None, max_length=32)


class TelegramAuthRequest(BaseModel):
    """initData is the only trusted identity source for the WebApp.

    Accepts the Telegram camelCase key (`initData`) as well as snake_case.
    """

    init_data: str = Field(min_length=10, max_length=8192)
    device_name: Optional[str] = Field(default=None, max_length=120)
    referral_code: Optional[str] = Field(default=None, max_length=16)

    @model_validator(mode="before")
    @classmethod
    def _accept_camel_case(cls, data):
        if isinstance(data, dict) and "initData" in data and "init_data" not in data:
            data = {**data, "init_data": data["initData"]}
        return data


class TelegramLinkRequest(BaseModel):
    init_data: str = Field(min_length=10)
    password: Optional[str] = None


class TokenPair(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int
    session_id: Optional[int] = None


class RefreshRequest(BaseModel):
    """Refresh payload.

    The WebApp sends the token in an httpOnly cookie, so the body is usually
    empty. Native/CLI clients may still pass it explicitly, hence `Optional`
    with a default of None instead of a required field (a required field made
    every cookie-only refresh fail with 422).
    """

    refresh_token: Optional[str] = None

    @model_validator(mode="before")
    @classmethod
    def _empty_body_ok(cls, data):
        # POST with no body at all must not raise: the cookie carries the token.
        return data if data is not None else {}


class DeviceSessionOut(ORMModel):
    id: int
    device_name: str
    device_type: str
    platform: Optional[str] = None
    ip_address: Optional[str] = None
    last_activity_at: Optional[datetime] = None
    created_at: Optional[datetime] = None
    is_active: bool = True
    is_current: bool = False


class DeviceListResponse(BaseModel):
    active: int
    limit: int
    sessions: List[DeviceSessionOut] = Field(default_factory=list)


class UserOut(ORMModel):
    id: int
    email: Optional[EmailStr] = None
    full_name: Optional[str] = None
    phone: Optional[str] = None
    language: str = "uz"
    telegram_id: Optional[int] = None
    telegram_username: Optional[str] = None
    balance: int = 0
    bonus_balance: int = 0
    referral_code: Optional[str] = None
    is_banned: bool = False
    created_at: Optional[datetime] = None


class ProfileOut(BaseModel):
    user: UserOut
    subscription: dict
    devices: DeviceListResponse
    referral_link: str
    referral_count: int = 0
    referral_earned: int = 0
    telegram_linked: bool = False


class UpdateProfileRequest(BaseModel):
    full_name: Optional[str] = Field(default=None, max_length=150)
    phone: Optional[str] = Field(default=None, max_length=32)
    language: Optional[str] = Field(default=None, pattern="^(uz|ru)$")


class ChangePasswordRequest(BaseModel):
    old_password: str
    new_password: str = Field(min_length=8, max_length=128)


class PasswordResetRequest(BaseModel):
    email: EmailStr


class PasswordResetConfirm(BaseModel):
    token: str
    new_password: str = Field(min_length=8, max_length=128)


class AuthResponse(BaseModel):
    tokens: TokenPair
    user: UserOut
    subscription: dict

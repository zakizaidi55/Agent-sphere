from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator


class RegisterRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=256)
    first_name: str | None = Field(default=None, max_length=128)
    last_name: str | None = Field(default=None, max_length=128)

    @field_validator("password")
    @classmethod
    def _password_strength(cls, value: str) -> str:
        if value.isdigit() or value.isalpha():
            raise ValueError(
                "Password must contain a mix of letters and numbers/symbols"
            )
        return value


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class UserRead(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: UUID
    email: str
    firstName: str | None = Field(default=None, validation_alias="first_name")
    lastName: str | None = Field(default=None, validation_alias="last_name")
    isActive: bool = Field(validation_alias="is_active")
    isVerified: bool = Field(validation_alias="is_verified")
    createdAt: datetime = Field(validation_alias="created_at")


class MembershipSummary(BaseModel):
    tenantId: UUID
    tenantName: str
    tenantSlug: str
    roleId: UUID
    roleName: str
    status: str


class MeResponse(BaseModel):
    user: UserRead
    memberships: list[MembershipSummary]


class TokenPairResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int


class RefreshRequest(BaseModel):
    # Optional: the refresh token may instead be supplied via the
    # HttpOnly `refresh_token` cookie set by /login and /refresh.
    refresh_token: str | None = None


class LogoutRequest(BaseModel):
    refresh_token: str | None = None


class MessageResponse(BaseModel):
    message: str

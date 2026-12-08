from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field


class MembershipRead(BaseModel):
    """A single member of an organization, as seen by other members."""

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: UUID
    userId: UUID = Field(validation_alias="user_id")
    email: str
    firstName: str | None = None
    lastName: str | None = None
    roleId: UUID = Field(validation_alias="role_id")
    roleName: str
    status: str
    joinedAt: datetime | None = Field(default=None, validation_alias="joined_at")
    createdAt: datetime = Field(validation_alias="created_at")


class InvitationCreate(BaseModel):
    email: EmailStr
    role_name: str = Field(
        default="member",
        description="Name of the role template to grant on acceptance.",
    )


class InvitationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: UUID
    email: str
    roleName: str
    status: str
    expiresAt: datetime = Field(validation_alias="expires_at")
    createdAt: datetime = Field(validation_alias="created_at")


class InvitationCreateResponse(BaseModel):
    invitation: InvitationRead
    # Only ever returned once, at creation time -- never persisted or
    # retrievable again. The caller is responsible for delivering this to
    # the invitee out-of-band (e.g. email); there is no email-sending
    # integration yet (tracked separately -- see
    # docs/PROJECT_COMPLETION_TRACKER.md).
    token: str


class InvitationAcceptRequest(BaseModel):
    token: str


class MembershipRoleUpdate(BaseModel):
    role_name: str


class MembershipStatusUpdate(BaseModel):
    status: str = Field(pattern=r"^(active|suspended)$")

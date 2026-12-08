"""Pydantic schemas for request validation and safe API responses."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field


class UserRegister(BaseModel):
    """Data required when a new user signs up."""

    email: EmailStr
    full_name: str = Field(..., min_length=1, max_length=255)
    password: str = Field(..., min_length=8, description="Minimum 8 characters")


class UserLogin(BaseModel):
    """Data required when an existing user logs in."""

    email: EmailStr
    password: str


class TokenResponse(BaseModel):
    """JWT access token returned after a successful login."""

    access_token: str
    token_type: str = "bearer"


class UserResponse(BaseModel):
    """User details returned to the client (never includes the password)."""

    id: int
    email: EmailStr
    full_name: str
    created_at: datetime

    # Allows Pydantic to read values directly from a SQLAlchemy User object.
    model_config = ConfigDict(from_attributes=True)


class UserPublicResponse(BaseModel):
    """Minimal public user info shared with other ShopSphere microservices."""

    id: int
    full_name: str

    model_config = ConfigDict(from_attributes=True)


class UserInternalResponse(BaseModel):
    """Internal user info (including email) shared only with trusted services."""

    id: int
    email: EmailStr
    full_name: str

    model_config = ConfigDict(from_attributes=True)

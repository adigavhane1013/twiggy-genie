import os
from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal
from uuid import UUID

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, EmailStr, Field, SecretStr, field_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .db import session
from .models import Profile, User
from .limits import MAX_BUDGET

router = APIRouter(prefix="/api")
DB = Annotated[Session, Depends(session)]
bearer = HTTPBearer(auto_error=False)
hasher = PasswordHasher()
secret = os.environ["JWT_SECRET"]
if len(secret) < 32:
    raise RuntimeError("Set a random JWT_SECRET of at least 32 characters")


class Preferences(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, from_attributes=True)
    city: Literal["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"]
    diet: Literal["veg", "jain", "eggetarian", "nonveg"]
    allergens: list[Annotated[str, Field(min_length=1, max_length=60)]] = Field(max_length=40)
    budget: int = Field(default=500, gt=0, le=MAX_BUDGET, strict=True)
    address: str | None = Field(default=None, min_length=1, max_length=500)

    @field_validator("allergens")
    @classmethod
    def normalize(cls, values):
        return sorted({v.casefold().replace(" ", "_") for v in values})


class Credentials(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: EmailStr
    password: SecretStr = Field(min_length=8, max_length=256)


class Signup(Credentials):
    profile: Preferences


class Token(BaseModel):
    token: str


def issue_token(user_id: UUID) -> Token:
    now = datetime.now(timezone.utc)
    claims = {"sub": str(user_id), "iat": now, "exp": now + timedelta(hours=24)}
    return Token(token=jwt.encode(claims, secret, algorithm="HS256"))


def current_id(auth: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]) -> UUID:
    if auth:
        try:
            payload = jwt.decode(auth.credentials, secret, algorithms=["HS256"],
                                 options={"require": ["sub", "iat", "exp"]})
            return UUID(payload["sub"])
        except (jwt.InvalidTokenError, ValueError, TypeError):
            pass
    raise HTTPException(401, "Invalid or expired token", headers={"WWW-Authenticate": "Bearer"})


def create_user(db: Session, profile: Preferences, credentials: Credentials | None = None):
    user = User()
    if credentials:
        user.email = credentials.email.casefold()
        user.password_hash = hasher.hash(credentials.password.get_secret_value())
    with db.begin():
        db.add(user)
        db.flush()
        user_id = user.id
        db.add(Profile(user_id=user_id, **profile.model_dump()))
    return issue_token(user_id)


@router.post("/eval/token")
def eval_token(profile: Preferences, db: DB) -> Token:
    return create_user(db, profile)


@router.post("/auth/signup", status_code=201)
def signup(data: Signup, db: DB) -> Token:
    if not data.profile.address:
        raise HTTPException(422, "A delivery address is required")
    try:
        return create_user(db, data.profile, data)
    except IntegrityError as exc:
        if getattr(exc.orig, "sqlstate", None) == "23505":
            raise HTTPException(409, "Email already registered") from exc
        raise


@router.post("/auth/login")
def login(data: Credentials, db: DB) -> Token:
    user = db.scalar(select(User).where(User.email == data.email.casefold()))
    if user and user.password_hash:
        try:
            hasher.verify(user.password_hash, data.password.get_secret_value())
            return issue_token(user.id)
        except VerifyMismatchError:
            pass
    raise HTTPException(401, "Invalid credentials")


@router.get("/profile")
def profile(user_id: Annotated[UUID, Depends(current_id)], db: DB) -> Preferences:
    record = db.get(Profile, user_id)
    if not record:
        raise HTTPException(401, "Unknown account")
    return Preferences.model_validate(record)

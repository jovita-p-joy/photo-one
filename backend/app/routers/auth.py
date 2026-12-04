"""Accounts: register, login, logout, me. The session is an httpOnly cookie (app/security.py)."""
from __future__ import annotations

import re
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, field_validator
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_session
from app.deps import current_user
from app.models import User
from app.ratelimit import client_ip, limiter
from app.security import clear_session_cookie, hash_password, set_session_cookie, verify_password

router = APIRouter(prefix="/api/auth", tags=["auth"])

# Deliberately simple: something@something.tld. Real proof of ownership is a verification
# email (later, with Brevo), not a stricter regex.
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def normalise_email(value: str) -> str:
    value = value.strip().lower()
    if len(value) > 254 or not EMAIL_RE.match(value):
        raise ValueError("Enter a valid email address.")
    return value


class RegisterIn(BaseModel):
    name: str
    email: str
    mobile: str
    password: str

    _email = field_validator("email")(normalise_email)

    @field_validator("name", "mobile")
    @classmethod
    def _not_blank(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("Required.")
        return v

    @field_validator("password")
    @classmethod
    def _password(cls, v: str) -> str:
        n = get_settings().password_min_length
        if len(v) < n:
            raise ValueError(f"Use at least {n} characters.")
        if len(v) > 256:  # argon2 can hash anything, but don't let huge inputs burn CPU
            raise ValueError("Too long.")
        return v


class LoginIn(BaseModel):
    email: str
    password: str

    @field_validator("email")
    @classmethod
    def _email(cls, v: str) -> str:
        return v.strip().lower()


class UserOut(BaseModel):
    id: uuid.UUID
    email: str
    name: str | None
    role: str
    is_guest: bool

    @classmethod
    def of(cls, u: User) -> "UserOut":
        return cls(id=u.id, email=u.email, name=u.name, role=u.role, is_guest=u.is_guest)


def _limit_auth(request: Request) -> None:
    s = get_settings()
    limiter.check(f"auth:ip:{client_ip(request)}", s.auth_rate_per_ip, s.auth_rate_window_s)


def find_registered(session: Session, email: str) -> User | None:
    return session.scalar(select(User).where(func.lower(User.email) == email.lower(),
                                             User.is_guest.is_(False)))


@router.post("/register", response_model=UserOut, status_code=201)
def register(body: RegisterIn, request: Request, response: Response,
             session: Session = Depends(get_session)) -> UserOut:
    _limit_auth(request)
    if find_registered(session, body.email):
        raise HTTPException(409, "An account with this email already exists. Please log in.")
    # Earlier guest orders with this email are NOT attached here: anyone can type any email.
    # Linking them needs proof of ownership (email verification), see docs/DECISIONS.md.
    user = User(name=body.name, email=body.email, mobile=body.mobile,
                password_hash=hash_password(body.password), role="customer", is_guest=False)
    session.add(user)
    try:
        session.commit()
    except IntegrityError:  # two registrations with the same email at the same moment
        session.rollback()
        raise HTTPException(409, "An account with this email already exists. Please log in.")
    set_session_cookie(response, user.id, user.role, guest=False)
    return UserOut.of(user)


@router.post("/login", response_model=UserOut)
def login(body: LoginIn, request: Request, response: Response,
          session: Session = Depends(get_session)) -> UserOut:
    _limit_auth(request)
    user = find_registered(session, body.email)
    # verify_password runs even when the user is missing (same timing); one message for both.
    if not verify_password(user.password_hash if user else None, body.password) or user is None:
        raise HTTPException(401, "Wrong email or password.")
    set_session_cookie(response, user.id, user.role, guest=False)
    return UserOut.of(user)


@router.post("/logout", status_code=204)
def logout() -> Response:
    response = Response(status_code=204)
    clear_session_cookie(response)
    return response


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(current_user)) -> UserOut:
    return UserOut.of(user)

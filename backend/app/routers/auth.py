"""Accounts: register, login, logout, me, email verification. The session is an httpOnly
cookie (app/security.py)."""
from __future__ import annotations

import re
import uuid

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, field_validator
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_session
from app.deps import current_user, optional_user, registered_user
from app.models import Order, User
from app.ratelimit import client_ip, limiter
from app.security import (clear_session_cookie, create_email_token, decode_email_token, hash_password,
                          set_session_cookie, verify_password)

router = APIRouter(prefix="/api/auth", tags=["auth"])

# Deliberately simple: something@something.tld. Real proof of ownership is the verification
# email, not a stricter regex.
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
    email_verified: bool

    @classmethod
    def of(cls, u: User) -> "UserOut":
        return cls(id=u.id, email=u.email, name=u.name, role=u.role, is_guest=u.is_guest,
                   email_verified=u.email_verified_at is not None)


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
    # They are linked when the email is verified (POST /verify-email), see docs/DECISIONS.md.
    user = User(name=body.name, email=body.email, mobile=body.mobile,
                password_hash=hash_password(body.password), role="customer", is_guest=False)
    session.add(user)
    try:
        session.flush()
        _queue_verification(session, user)
        session.commit()
    except IntegrityError:  # two registrations with the same email at the same moment
        session.rollback()
        raise HTTPException(409, "An account with this email already exists. Please log in.")
    set_session_cookie(response, user.id, user.role, guest=False, token_version=user.token_version or 0)
    return UserOut.of(user)


@router.post("/login", response_model=UserOut)
def login(body: LoginIn, request: Request, response: Response,
          session: Session = Depends(get_session)) -> UserOut:
    _limit_auth(request)
    user = find_registered(session, body.email)
    # verify_password runs even when the user is missing (same timing); one message for both.
    if not verify_password(user.password_hash if user else None, body.password) or user is None:
        raise HTTPException(401, "Wrong email or password.")
    set_session_cookie(response, user.id, user.role, guest=False, token_version=user.token_version or 0)
    return UserOut.of(user)


@router.post("/logout", status_code=204)
def logout(session: Session = Depends(get_session), user: User | None = Depends(optional_user)) -> Response:
    """Ends the session: clears the cookie AND revokes the token, so a copy of it (another
    device, a stolen cookie) stops working too. That signs this user out everywhere: a JWT
    session has no per-device record to revoke one at a time."""
    if user is not None:
        # One UPDATE (token_version + 1 in the database), so two logouts at once both count.
        session.execute(update(User).where(User.id == user.id).values(token_version=User.token_version + 1))
        session.commit()
    response = Response(status_code=204)
    clear_session_cookie(response)
    return response


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(current_user)) -> UserOut:
    return UserOut.of(user)


# ------------------------------------------------------------------ email verification

def _queue_verification(session: Session, user: User) -> None:
    from app import emails

    token = create_email_token(user.id, user.email)
    emails.queue_verify_email(session, user, emails.frontend_url(f"/verify-email?token={token}"))


@router.post("/verify-email/resend", status_code=202)
def resend_verification(request: Request, session: Session = Depends(get_session),
                        user: User = Depends(registered_user)) -> dict:
    _limit_auth(request)
    if user.email_verified_at is not None:
        return {"status": "already_verified"}
    _queue_verification(session, user)
    session.commit()
    return {"status": "sent"}


class VerifyIn(BaseModel):
    token: str


class VerifyOut(BaseModel):
    email_verified: bool
    linked_orders: int   # earlier guest orders with this email, now in the account


@router.post("/verify-email", response_model=VerifyOut)
def verify_email(body: VerifyIn, request: Request,
                 session: Session = Depends(get_session)) -> VerifyOut:
    """Confirm the email (the link in the verification email carries the token). Proof of
    ownership, so now the guest orders placed with this email are moved to the account."""
    _limit_auth(request)
    claims = decode_email_token(body.token)
    user = session.get(User, claims[0], with_for_update=True) if claims else None
    if user is None or user.is_guest or user.email.lower() != claims[1].lower():
        raise HTTPException(400, "This verification link is invalid or has expired.")
    if user.email_verified_at is None:
        user.email_verified_at = datetime.now(timezone.utc)
    # Every order of a GUEST row with the same email (case-insensitive) moves to the account.
    # Points are not added for them afterwards: points are for orders paid with an account.
    guests = select(User.id).where(User.is_guest.is_(True), func.lower(User.email) == user.email.lower())
    moved = session.execute(update(Order).where(Order.user_id.in_(guests)).values(user_id=user.id)
                            .execution_options(synchronize_session=False)).rowcount
    session.commit()
    return VerifyOut(email_verified=True, linked_orders=moved)
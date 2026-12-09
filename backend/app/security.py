"""Passwords (argon2id) and the session cookie (a JWT, httpOnly).

The JWT holds only the user id, role and guest flag, signed with JWT_SECRET (HS256).
It is stateless: logout deletes the cookie, but a copied token stays valid until it expires
(session_days). Good enough for now; a token_version column could revoke tokens later.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import Response

from app.config import get_settings

_hasher = PasswordHasher()  # argon2id with the library's recommended cost parameters
# Hash of a random password, used when the email is unknown so a failed login takes the
# same time either way (otherwise response time would reveal which emails have accounts).
_DUMMY_HASH = _hasher.hash(uuid.uuid4().hex)


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str | None, password: str) -> bool:
    """True if the password matches. A missing hash (guest row / unknown email) still costs
    one argon2 verify, then returns False."""
    try:
        return _hasher.verify(password_hash or _DUMMY_HASH, password) and password_hash is not None
    except (VerificationError, InvalidHashError):
        return False


@dataclass(frozen=True)
class SessionClaims:
    user_id: uuid.UUID
    role: str
    guest: bool
    token_version: int = 0        # must equal users.token_version (logout adds 1: revoked)


def create_token(user_id: uuid.UUID, role: str, guest: bool, token_version: int = 0) -> str:
    s = get_settings()
    now = datetime.now(timezone.utc)
    payload = {"sub": str(user_id), "role": role, "guest": guest, "tv": int(token_version),
               "iat": now, "exp": now + timedelta(days=s.session_days)}
    return jwt.encode(payload, s.jwt_secret, algorithm="HS256")


def decode_token(token: str) -> SessionClaims | None:
    """Claims from a valid, unexpired token; None for anything else (tampered, expired, junk)."""
    try:
        # algorithms=[...] pins HS256 so a token claiming another algorithm ("none") is refused.
        p = jwt.decode(token, get_settings().jwt_secret, algorithms=["HS256"],
                       options={"require": ["sub", "exp"]})
        if "purpose" in p:  # an email-verification token is not a session
            return None
        # Tokens made before token_version existed have no "tv": version 0, like the column.
        return SessionClaims(uuid.UUID(p["sub"]), p.get("role", "customer"), bool(p.get("guest")),
                             int(p.get("tv", 0)))
    except (jwt.PyJWTError, ValueError, KeyError):
        return None


def create_email_token(user_id: uuid.UUID, email: str) -> str:
    """Email-verification token. 'purpose' keeps it from ever working as a session token (and
    a session token from working here); 'email' makes it void if the account's email changes."""
    s = get_settings()
    now = datetime.now(timezone.utc)
    payload = {"sub": str(user_id), "email": email, "purpose": "verify_email",
               "iat": now, "exp": now + timedelta(hours=s.verify_email_hours)}
    return jwt.encode(payload, s.jwt_secret, algorithm="HS256")


def decode_email_token(token: str) -> tuple[uuid.UUID, str] | None:
    """(user id, email) from a valid verification token, else None."""
    try:
        p = jwt.decode(token, get_settings().jwt_secret, algorithms=["HS256"],
                       options={"require": ["sub", "exp", "purpose", "email"]})
        if p["purpose"] != "verify_email":
            return None
        return uuid.UUID(p["sub"]), str(p["email"])
    except (jwt.PyJWTError, ValueError, KeyError):
        return None


def set_session_cookie(response: Response, user_id: uuid.UUID, role: str, guest: bool,
                       token_version: int = 0) -> None:
    s = get_settings()
    response.set_cookie(
        s.session_cookie_name, create_token(user_id, role, guest, token_version),
        max_age=s.session_days * 86400,
        httponly=True,          # page JavaScript cannot read it (limits XSS damage)
        secure=s.cookie_secure,  # only sent over HTTPS (browsers treat localhost as secure)
        samesite="lax",         # not sent on cross-site POSTs: basic CSRF protection
        path="/",
    )


def clear_session_cookie(response: Response) -> None:
    s = get_settings()
    response.delete_cookie(s.session_cookie_name, path="/", httponly=True,
                           secure=s.cookie_secure, samesite="lax")

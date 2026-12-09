"""FastAPI dependencies: who is calling, and loading an order they are allowed to see."""
from __future__ import annotations

import uuid

from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_session
from app.models import Order, User
from app.security import decode_token


def optional_user(request: Request, session: Session = Depends(get_session)) -> User | None:
    """The logged-in (or guest) user from the session cookie, or None."""
    token = request.cookies.get(get_settings().session_cookie_name)
    claims = decode_token(token) if token else None
    if claims is None:
        return None
    # Role comes from the DB, not the token: a demoted admin loses access at once.
    user = session.get(User, claims.user_id)
    # A token from before the user's last logout is revoked (see User.token_version).
    if user is None or claims.token_version != (user.token_version or 0):
        return None
    return user


def current_user(user: User | None = Depends(optional_user)) -> User:
    """Any session, guest included."""
    if user is None:
        raise HTTPException(401, "Please log in.")
    return user


def registered_user(user: User = Depends(current_user)) -> User:
    """A real account (order history, reward points). Guests get 403."""
    if user.is_guest:
        raise HTTPException(403, "Create an account to see your order history.")
    return user


def require_admin(user: User = Depends(current_user)) -> User:
    if user.role != "admin":
        raise HTTPException(403, "Admins only.")
    return user


def load_order_for(session: Session, user: User, order_id: uuid.UUID) -> Order:
    """The order if `user` owns it or is an admin. Otherwise 404, not 403, so a caller cannot
    tell someone else's order id from a non-existent one."""
    order = session.get(Order, order_id)
    if order is None or (order.user_id != user.id and user.role != "admin"):
        raise HTTPException(404, "Order not found.")
    return order

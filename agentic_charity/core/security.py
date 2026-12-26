import base64
import hashlib
import hmac
import secrets

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select

from .db import User


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
    return base64.b64encode(salt).decode() + "$" + base64.b64encode(digest).decode()


def check_password(password: str, stored: str) -> bool:
    salt, digest = (base64.b64decode(part) for part in stored.split("$"))
    actual = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
    return hmac.compare_digest(actual, digest)


_DUMMY = hash_password("timing-equaliser")


def authenticate(db, username: str, password: str) -> User | None:
    user = db.scalar(select(User).where(User.username == username))
    ok = check_password(password, user.password_hash if user else _DUMMY)
    return user if user and ok else None


def get_db(request: Request):
    with request.app.state.sessions() as db:
        yield db


def current_user(request: Request, db=Depends(get_db)) -> User:
    user_id = request.session.get("user_id")
    user = db.get(User, user_id) if user_id else None
    if user is None:
        raise HTTPException(303, headers={"Location": "/login"})
    return user


def approver(user: User = Depends(current_user)) -> User:
    if user.role != "approver":
        raise HTTPException(403, "This action needs the approver role")
    return user


def csrf_token(request: Request) -> str:
    return request.session.setdefault("csrf", secrets.token_urlsafe(24))


async def check_csrf(request: Request) -> None:
    form = await request.form()
    expected = request.session.get("csrf", "")
    if not expected or not hmac.compare_digest(str(form.get("csrf", "")), expected):
        raise HTTPException(403, "The form expired. Reload the page and try again.")

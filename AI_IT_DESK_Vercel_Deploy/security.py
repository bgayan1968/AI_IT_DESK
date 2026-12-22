import os
from datetime import datetime, timezone
from typing import Any

import bcrypt
from fastapi import HTTPException, Request, Response
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from db import get_connection


COOKIE_NAME = "itdesk_session"
SESSION_MAX_AGE_SECONDS = 12 * 60 * 60


def _serializer() -> URLSafeTimedSerializer:
    secret = os.getenv("SESSION_SECRET", "")
    if len(secret) < 32:
        raise HTTPException(
            status_code=503,
            detail="Staff login is not configured. Set SESSION_SECRET to a random value of at least 32 characters.",
        )
    return URLSafeTimedSerializer(secret, salt="ai-it-desk-session")


def set_session_cookie(response: Response, user: dict[str, Any]) -> None:
    serializer = _serializer()
    token = serializer.dumps(
        {
            "id": user["id"],
            "username": user["username"],
            "full_name": user["full_name"],
            "desk": user["desk"],
            "role": user["role"],
            "issued_at": datetime.now(timezone.utc).isoformat(),
        }
    )
    response.set_cookie(
        COOKIE_NAME,
        token,
        max_age=SESSION_MAX_AGE_SECONDS,
        httponly=True,
        secure=os.getenv("VERCEL") == "1",
        samesite="strict",
        path="/",
    )


def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(
        COOKIE_NAME,
        path="/",
        httponly=True,
        secure=os.getenv("VERCEL") == "1",
        samesite="strict",
    )


def current_user(request: Request) -> dict[str, Any]:
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        raise HTTPException(status_code=401, detail="Please sign in.")
    try:
        user = _serializer().loads(token, max_age=SESSION_MAX_AGE_SECONDS)
    except SignatureExpired as exc:
        raise HTTPException(status_code=401, detail="Your session expired. Please sign in again.") from exc
    except BadSignature as exc:
        raise HTTPException(status_code=401, detail="Your session is invalid. Please sign in again.") from exc
    with get_connection() as connection:
        active_user = connection.execute(
            """
            SELECT id, username, full_name, desk, role
            FROM support_users WHERE id = %s AND username = %s AND is_active = TRUE
            """,
            (user.get("id"), user.get("username")),
        ).fetchone()
    if not active_user:
        raise HTTPException(status_code=401, detail="This account is no longer active. Please contact an administrator.")
    return active_user


def require_role(request: Request, *roles: str) -> dict[str, Any]:
    user = current_user(request)
    if user.get("role") not in roles:
        raise HTTPException(status_code=403, detail="You are not authorized to perform this action.")
    return user


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode("utf-8"), password_hash.encode("utf-8"))
    except (ValueError, TypeError):
        return False


def hash_password(password: str) -> str:
    if len(password) < 12:
        raise ValueError("Passwords must be at least 12 characters.")
    if len(password.encode("utf-8")) > 72:
        raise ValueError("Passwords must be at most 72 UTF-8 bytes.")
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")

"""
Auth building blocks: hashing passwords, and creating/reading the JWT that
proves who's logged in.

How the login session works, in short:
1. User logs in with email + password
2. We check the password against the stored hash with bcrypt
3. If it matches, we create a JWT (a signed token containing the user's id)
   and send it back as an HttpOnly cookie
4. On every later request, the browser sends that cookie automatically;
   we verify its signature and read the user id back out of it

JWT here is just a signed, tamper-proof way to say "this is user #7" without
needing a database lookup on every request to check if a session is valid -
the signature itself is the proof.
"""

import os
from datetime import datetime, timedelta, timezone

import bcrypt
import jwt
from fastapi import Cookie, HTTPException

JWT_SECRET = os.environ.get("JWT_SECRET", "dev-only-secret-change-this-in-production")
JWT_ALGORITHM = "HS256"
TOKEN_EXPIRY_DAYS = 30

COOKIE_NAME = "finflow_session"


def hash_password(password):
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


def verify_password(password, password_hash):
    return bcrypt.checkpw(password.encode(), password_hash.encode())


def create_token(user_id):
    payload = {
        "user_id": user_id,
        "exp": datetime.now(timezone.utc) + timedelta(days=TOKEN_EXPIRY_DAYS),
    }
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)


def decode_token(token):
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
        return payload["user_id"]
    except jwt.PyJWTError:
        return None


def get_current_user_id(finflow_session: str = Cookie(default=None)):
    """
    A FastAPI dependency - add `user_id: int = Depends(get_current_user_id)`
    as a parameter to any route that should require login. FastAPI reads
    the cookie, this function validates it, and raises 401 automatically
    if it's missing or invalid - the route function itself never has to
    check this manually.
    """
    if not finflow_session:
        raise HTTPException(401, "Not logged in")

    user_id = decode_token(finflow_session)
    if user_id is None:
        raise HTTPException(401, "Session expired or invalid - please log in again")

    return user_id

"""Shared FastAPI dependencies, including the auth 'middleware' (bearer token -> current user).

Every protected route depends on CurrentUser. The user is re-loaded from the DB on every request,
so disabling an account or un-verifying it takes effect immediately, not when the JWT expires."""
from __future__ import annotations

from typing import Annotated

import httpx
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from sql_database_agent.database import auth_repo
from sql_database_agent.database.models import User
from sql_database_agent.database.session import get_session
from sql_database_agent.service import security

# auto_error=False so we return our own 401 (HTTPBearer's default is 403 on a missing header).
_bearer = HTTPBearer(auto_error=False)


def get_http_client(request: Request) -> httpx.AsyncClient:
    """Shared client created in main.py's lifespan."""
    return request.app.state.http_client


async def get_current_user(
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    db: Annotated[AsyncSession, Depends(get_session)],
) -> User:
    unauthorized = HTTPException(
        status.HTTP_401_UNAUTHORIZED, "Not authenticated.", headers={"WWW-Authenticate": "Bearer"})
    if creds is None:
        raise unauthorized
    user_id = security.decode_access_token(creds.credentials)
    if user_id is None:
        raise unauthorized
    user = await auth_repo.get_user_by_id(db, user_id)
    if user is None or not user.is_active or not user.is_verified:
        raise unauthorized
    return user


async def require_admin(user: Annotated[User, Depends(get_current_user)]) -> User:
    if not user.is_admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Admin access required.")
    return user


# Handy aliases so route signatures stay short.
DbSession = Annotated[AsyncSession, Depends(get_session)]
HttpClient = Annotated[httpx.AsyncClient, Depends(get_http_client)]
CurrentUser = Annotated[User, Depends(get_current_user)]

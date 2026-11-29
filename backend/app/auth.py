"""OIDC bearer-token validation + role extraction (Keycloak realm roles)."""
import logging
from dataclasses import dataclass

import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from .config import settings

ROLE_ORDER = ("hr_admin", "manager", "employee")  # highest privilege first
log = logging.getLogger("securehr.audit")
_bearer = HTTPBearer(auto_error=False)
_jwks = jwt.PyJWKClient(settings.oidc_jwks_url, cache_keys=True)


@dataclass(frozen=True)
class User:
    sub: str
    username: str
    role: str
    emp_no: int | None


def decode_token(token: str) -> dict:
    key = _jwks.get_signing_key_from_jwt(token).key
    return jwt.decode(
        token, key, algorithms=["RS256"],
        audience=settings.oidc_audience, issuer=settings.oidc_issuer,
        options={"require": ["exp", "iss", "aud", "sub"]},
    )


def user_from_claims(claims: dict) -> User:
    roles = claims.get("realm_access", {}).get("roles", [])
    role = next((r for r in ROLE_ORDER if r in roles), None)
    if role is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "No portal role assigned")
    emp = claims.get("emp_no")
    return User(claims["sub"], claims.get("preferred_username", claims["sub"]), role,
                int(emp) if emp is not None else None)


def _audit_denied(request: Request, user: User, reason: str, required: tuple[str, ...] = ()) -> None:
    """Record a request from a logged-in user that was refused. An audit failure must never change the response."""
    try:
        from .db import session  # imported here because db.py imports this module

        detail: dict = {"method": request.method, "reason": reason}
        if required:
            detail["required"] = list(required)
        with session(user, "denied", request.url.path.lstrip("/"), detail):
            pass
    except Exception:  # noqa: BLE001
        log.warning("could not write audit entry for a denied request", exc_info=True)


def _has_left(user: User) -> bool:
    """True when this person's departure date (hr.separations) is today or earlier. Asked through app.has_left(), which
    answers for one employee number without letting the caller read hr.separations."""
    import psycopg.errors

    from .db import session  # imported here because db.py imports this module

    try:
        with session(user, "read", "auth/employment", audit=False) as cur:
            cur.execute("SELECT app.has_left(%s) AS gone", (user.emp_no,))
            return bool(cur.fetchone()["gone"])
    except psycopg.errors.UndefinedFunction:
        # db/post/10_hr_offboarding.sql not applied yet (mid-upgrade): nobody can have been offboarded, so let them in
        log.warning("app.has_left() is missing: apply db/post/10_hr_offboarding.sql")
        return False


def current_user(request: Request, creds: HTTPAuthorizationCredentials | None = Depends(_bearer)) -> User:
    if creds is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Missing bearer token",
                            headers={"WWW-Authenticate": "Bearer"})
    try:
        claims = decode_token(creds.credentials)
    except jwt.PyJWTError as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, f"Invalid token: {exc.__class__.__name__}",
                            headers={"WWW-Authenticate": "Bearer"}) from exc
    try:
        user = user_from_claims(claims)
    except HTTPException:
        sub = claims["sub"]
        _audit_denied(request, User(sub, claims.get("preferred_username", sub), "none", None), "no portal role")
        raise
    # Offboarded people keep their directory account until IT disables it; the portal closes on the leaving date.
    if user.emp_no is not None and _has_left(user):
        _audit_denied(request, user, "employment ended")
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Your employment has ended, so your access to the portal is closed.")
    return user


def require_role(*allowed: str):
    def dep(request: Request, user: User = Depends(current_user)) -> User:
        if user.role not in allowed:
            _audit_denied(request, user, "insufficient role", allowed)
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Insufficient role")
        return user
    return dep

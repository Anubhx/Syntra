"""Clerk session JWT verification for Syntra's FastAPI control plane."""

from __future__ import annotations

import base64
import os
from functools import lru_cache
from pathlib import Path
from typing import Any

import jwt
from dotenv import dotenv_values
from fastapi import HTTPException, Request

from syntra.config import is_deployed

DEFAULT_CLERK_PUBLISHABLE_KEY = "pk_test_Ym9zcy1wb2xsaXdvZy00MzI5LmNsZXJrLmFjY291bnRzLmRldiQ"


class AuthNotConfigured(RuntimeError):
    """Sign-in can't be verified because Clerk isn't set up."""


def _resolve_publishable_key(env_files: list[Path] | None = None) -> str:
    for var in (
        "CLERK_PUBLISHABLE_KEY",
        "VITE_CLERK_PUBLISHABLE_KEY",
        "NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY",
    ):
        val = os.getenv(var)
        if val and val.strip():
            return val.strip()

    for path in env_files or [Path(".env.local"), Path(".env")]:
        if path.exists():
            vals = dotenv_values(path)
            for var in (
                "CLERK_PUBLISHABLE_KEY",
                "VITE_CLERK_PUBLISHABLE_KEY",
                "NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY",
            ):
                raw = vals.get(var)
                if raw and raw.strip():
                    return raw.strip()

    if is_deployed():
        raise AuthNotConfigured("No Clerk publishable key is set on this deployment.")
    return DEFAULT_CLERK_PUBLISHABLE_KEY


def derive_clerk_issuer(publishable_key: str) -> str:
    """Decode Clerk's publishable key (`pk_test_<b64>` / `pk_live_<b64>`) into its issuer URL."""
    parts = publishable_key.split("_", 2)
    if len(parts) != 3:
        raise ValueError("Invalid Clerk publishable key format.")
    encoded = parts[2]
    padded = encoded + "=" * (-len(encoded) % 4)
    decoded = base64.b64decode(padded).decode("utf-8").rstrip("$").strip()
    if not decoded:
        raise ValueError("Empty Clerk frontend API domain.")
    return f"https://{decoded}"


@lru_cache(maxsize=4)
def _get_jwk_client(jwks_url: str) -> jwt.PyJWKClient:
    return jwt.PyJWKClient(jwks_url, cache_jwk_set=True, lifespan=3600)


def get_clerk_issuer_and_jwks() -> tuple[str, str]:
    issuer = (os.getenv("CLERK_ISSUER") or "").strip()
    if not issuer:
        pk = _resolve_publishable_key()
        issuer = derive_clerk_issuer(pk)
    jwks_url = (os.getenv("CLERK_JWKS_URL") or "").strip() or f"{issuer.rstrip('/')}/.well-known/jwks.json"
    return issuer, jwks_url


def verify_clerk_token(token: str) -> dict[str, Any]:
    """Verify a Clerk session JWT using Clerk's JWKS endpoint and return its claims."""
    issuer, jwks_url = get_clerk_issuer_and_jwks()
    jwk_client = _get_jwk_client(jwks_url)
    signing_key = jwk_client.get_signing_key_from_jwt(token)
    claims: dict[str, Any] = jwt.decode(
        token,
        signing_key.key,
        algorithms=["RS256"],
        issuer=issuer,
        leeway=5,
        options={"verify_aud": False, "require": ["exp", "iat", "sub"]},
    )
    if not claims.get("sub"):
        raise jwt.InvalidTokenError("Missing subject claim.")
    # Clerk puts the origin the session was made for in `azp`. When a list is set, nothing else is accepted.
    parties = [p.strip().rstrip("/") for p in os.getenv("CLERK_AUTHORIZED_PARTIES", "").split(",") if p.strip()]
    if parties and claims.get("azp") not in parties:
        raise jwt.InvalidTokenError("Token was issued for another site.")
    return claims


def auth_configured() -> bool:
    try:
        get_clerk_issuer_and_jwks()
        return True
    except Exception:
        return False


def extract_bearer_token(request: Request) -> str | None:
    """Tokens are only read from the header: in a URL they would end up in logs and browser history."""
    auth_header = request.headers.get("authorization") or ""
    if auth_header.lower().startswith("bearer "):
        return auth_header[7:].strip() or None
    return None


async def require_clerk_user(request: Request) -> dict[str, Any]:
    """FastAPI dependency enforcing an authenticated Clerk user session."""
    token = extract_bearer_token(request)
    if not token:
        raise HTTPException(status_code=401, detail="Sign in to run tasks in Syntra.")
    try:
        return verify_clerk_token(token)
    except AuthNotConfigured:
        raise HTTPException(status_code=503, detail="Sign-in isn't set up on this deployment.") from None
    except jwt.PyJWKClientConnectionError:
        raise HTTPException(status_code=503, detail="The sign-in service can't be reached. Try again in a moment.") from None
    except Exception:
        raise HTTPException(status_code=401, detail="Invalid or expired session. Please sign in again.") from None

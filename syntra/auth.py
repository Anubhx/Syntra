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

DEFAULT_CLERK_PUBLISHABLE_KEY = "pk_test_Ym9zcy1wb2xsaXdvZy00MzI5LmNsZXJrLmFjY291bnRzLmRldiQ"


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
        options={"verify_aud": False},
    )
    if not claims.get("sub"):
        raise jwt.InvalidTokenError("Missing subject claim.")
    return claims


def extract_bearer_or_query_token(request: Request) -> str | None:
    auth_header = request.headers.get("authorization") or ""
    if auth_header.lower().startswith("bearer "):
        token = auth_header[7:].strip()
        if token:
            return token
    # EventSource and PDF download links cannot send custom Authorization headers.
    if request.url.path.endswith("/events/stream") or request.url.path.endswith("/report.pdf"):
        q_token = (request.query_params.get("token") or "").strip()
        if q_token:
            return q_token
    return None


async def require_clerk_user(request: Request) -> dict[str, Any]:
    """FastAPI dependency enforcing an authenticated Clerk user session."""
    token = extract_bearer_or_query_token(request)
    if not token:
        raise HTTPException(status_code=401, detail="Sign in to run tasks in Syntra.")
    try:
        return verify_clerk_token(token)
    except Exception:
        raise HTTPException(status_code=401, detail="Invalid or expired session. Please sign in again.") from None

"""Vercel Python serverless ASGI entrypoint for Syntra's FastAPI control plane."""

from syntra.api import app

__all__ = ["app"]

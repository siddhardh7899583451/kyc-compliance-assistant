"""Small role-token authentication boundary for the local demo."""

import hmac
import os
from dataclasses import dataclass

from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

_bearer = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class Actor:
    actor_id: str
    role: str


_DEFAULT_DEV_TOKENS = frozenset({"dev-maker-token", "dev-checker-token"})


def validate_runtime_auth_config() -> None:
    """Refuse to start in production with empty, default dev, or shared maker/checker tokens."""
    if os.getenv("APP_ENV", "").strip().lower() != "production":
        return
    maker_token = os.getenv("KYC_MAKER_TOKEN", "").strip()
    checker_token = os.getenv("KYC_CHECKER_TOKEN", "").strip()
    if not maker_token or not checker_token:
        raise RuntimeError("APP_ENV=production requires non-empty KYC_MAKER_TOKEN and KYC_CHECKER_TOKEN")
    if maker_token in _DEFAULT_DEV_TOKENS or checker_token in _DEFAULT_DEV_TOKENS:
        raise RuntimeError("APP_ENV=production cannot use default dev bearer tokens")
    if hmac.compare_digest(maker_token, checker_token):
        raise RuntimeError("APP_ENV=production requires distinct maker and checker bearer tokens")


def get_actor(credentials: HTTPAuthorizationCredentials | None = Depends(_bearer)) -> Actor:
    if credentials is None or not credentials.credentials:
        raise HTTPException(status_code=401, detail="Bearer token required")
    maker_token = os.getenv("KYC_MAKER_TOKEN", "dev-maker-token")
    checker_token = os.getenv("KYC_CHECKER_TOKEN", "dev-checker-token")
    presented = credentials.credentials
    if maker_token and hmac.compare_digest(presented, maker_token):
        return Actor("demo-maker", "maker")
    if checker_token and hmac.compare_digest(presented, checker_token):
        return Actor("demo-checker", "checker")
    raise HTTPException(status_code=401, detail="Invalid bearer token")

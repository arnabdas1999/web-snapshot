"""Authentication and authorization for the Web Snapshot API."""

import os
import logging
import secrets
from typing import Optional
from functools import wraps

from fastapi import HTTPException, Security, Depends
from fastapi.security import APIKeyHeader

logger = logging.getLogger(__name__)

# API Key security scheme
api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


class APIKeyManager:
    """Manages API keys for authentication."""

    def __init__(self):
        """Initialize the API key manager."""
        self._keys: set[str] = set()
        self._admin_keys: set[str] = set()
        self._load_keys_from_env()

    def _load_keys_from_env(self):
        """Load API keys from environment variables."""
        # Comma-separated list of API keys
        keys_str = os.getenv("WEB_SNAPSHOT_API_KEYS", "")
        if keys_str:
            for key in keys_str.split(","):
                key = key.strip()
                if key:
                    self._keys.add(key)
                    logger.info(f"Loaded API key: ...{key[-8:]}")

        # Admin keys have full access including destructive operations
        admin_keys_str = os.getenv("WEB_SNAPSHOT_ADMIN_API_KEYS", "")
        if admin_keys_str:
            for key in admin_keys_str.split(","):
                key = key.strip()
                if key:
                    self._admin_keys.add(key)
                    self._keys.add(key)  # Admin keys are also valid regular keys
                    logger.info(f"Loaded admin API key: ...{key[-8:]}")

        # Generate a default key in development if none configured
        if not self._keys and os.getenv("ENVIRONMENT", "development").lower() == "development":
            default_key = secrets.token_urlsafe(32)
            self._keys.add(default_key)
            logger.warning(
                f"No API keys configured. Generated temporary key for development: {default_key}"
            )

    def validate_key(self, api_key: Optional[str]) -> bool:
        """Validate if the API key is valid."""
        if not api_key:
            return False
        return api_key in self._keys

    def is_admin_key(self, api_key: Optional[str]) -> bool:
        """Check if the API key has admin privileges."""
        if not api_key:
            return False
        return api_key in self._admin_keys

    def generate_key(self, is_admin: bool = False) -> str:
        """Generate a new API key."""
        new_key = secrets.token_urlsafe(32)
        self._keys.add(new_key)
        if is_admin:
            self._admin_keys.add(new_key)
        return new_key


# Global API key manager instance
api_key_manager = APIKeyManager()


async def get_current_api_key(api_key: Optional[str] = Security(api_key_header)) -> Optional[str]:
    """Get and validate the current API key from the request header."""
    # If no keys are configured (development mode), allow all requests
    if not api_key_manager._keys:
        return None

    if api_key_manager.validate_key(api_key):
        return api_key

    return None


async def require_auth(api_key: Optional[str] = Security(api_key_header)) -> str:
    """Dependency to require authentication."""
    # Check if auth is disabled
    if os.getenv("DISABLE_AUTH", "").lower() in ("true", "1", "yes"):
        return "anonymous"

    if api_key_manager.validate_key(api_key):
        return api_key

    raise HTTPException(
        status_code=401,
        detail="Invalid or missing API key",
        headers={"WWW-Authenticate": "ApiKey"},
    )


async def require_admin(api_key: Optional[str] = Security(api_key_header)) -> str:
    """Dependency to require admin privileges."""
    if api_key_manager.is_admin_key(api_key):
        return api_key

    raise HTTPException(
        status_code=403,
        detail="Admin privileges required",
        headers={"WWW-Authenticate": "ApiKey"},
    )


def check_read_permission(api_key: Optional[str]) -> bool:
    """Check if the API key has read permission."""
    if not api_key_manager._keys:
        return True  # Auth disabled
    return api_key_manager.validate_key(api_key)


def check_write_permission(api_key: Optional[str]) -> bool:
    """Check if the API key has write permission."""
    if not api_key_manager._keys:
        return True  # Auth disabled
    return api_key_manager.is_admin_key(api_key)


def check_delete_permission(api_key: Optional[str]) -> bool:
    """Check if the API key has delete permission."""
    if not api_key_manager._keys:
        return True  # Auth disabled
    return api_key_manager.is_admin_key(api_key)

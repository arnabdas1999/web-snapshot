"""Rate limiting configuration for the Web Snapshot API."""

import os
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.util import get_remote_address
from slowapi.errors import RateLimitExceeded

# Get rate limit from environment or use sensible defaults
DEFAULT_RATE_LIMIT = os.getenv("RATE_LIMIT_DEFAULT", "100/minute")
SEARCH_RATE_LIMIT = os.getenv("RATE_LIMIT_SEARCH", "60/minute")
INDEX_RATE_LIMIT = os.getenv("RATE_LIMIT_INDEX", "30/minute")
ADMIN_RATE_LIMIT = os.getenv("RATE_LIMIT_ADMIN", "10/minute")

# Create limiter instance with key function based on API key or IP
limiter = Limiter(
    key_func=get_remote_address,
    default_limits=[DEFAULT_RATE_LIMIT]
)


def get_rate_limit_headers(request) -> dict:
    """Get rate limit info from request state."""
    return {
        "X-RateLimit-Limit": str(request.state.view_rate_limit),
        "X-RateLimit-Remaining": str(request.state.rate_limit_remaining),
        "X-RateLimit-Reset": str(request.state.rate_limit_reset),
    }

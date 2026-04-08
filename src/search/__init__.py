"""Search module for querying the web snapshot."""

from .vespa_client import VespaClient, SearchResponse, SearchResult
from .api import app

__all__ = [
    'VespaClient',
    'SearchResponse',
    'SearchResult',
    'app',
]

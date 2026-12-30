"""
Search API for Offline Web Snapshot

FastAPI-based REST API for querying the offline web snapshot.
"""

import logging
import os
import time
from typing import Optional
from contextlib import asynccontextmanager
from uuid import uuid4

from pathlib import Path

from fastapi import FastAPI, HTTPException, Query, Depends, Request, APIRouter
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import HTMLResponse, PlainTextResponse
from pydantic import BaseModel, Field
from prometheus_client import Counter, Histogram, generate_latest, REGISTRY
from slowapi import Limiter
from slowapi.util import get_remote_address
from slowapi.errors import RateLimitExceeded

from .vespa_client import VespaClient, SearchResponse
from ..security.auth import require_auth, get_current_api_key, check_read_permission, check_delete_permission
from ..security.rate_limit import SEARCH_RATE_LIMIT, INDEX_RATE_LIMIT, ADMIN_RATE_LIMIT

logger = logging.getLogger(__name__)

# Metrics - avoid duplicate registration
def _get_or_create_counter(name, doc, labels=None):
    """Get existing counter or create new one."""
    try:
        if name in REGISTRY._names_to_collectors:
            return REGISTRY._names_to_collectors[name]
    except AttributeError:
        pass
    return Counter(name, doc, labels or [])

def _get_or_create_histogram(name, doc):
    """Get existing histogram or create new one."""
    try:
        if name in REGISTRY._names_to_collectors:
            return REGISTRY._names_to_collectors[name]
    except AttributeError:
        pass
    return Histogram(name, doc)

SEARCH_COUNT = _get_or_create_counter('web_snapshot_search_requests', 'Total search requests', ['type'])
SEARCH_LATENCY = _get_or_create_histogram('web_snapshot_search_latency', 'Search latency in seconds')

# Rate limiter
limiter = Limiter(key_func=get_remote_address)


def _rate_limit_exceeded_handler(request: Request, exc: RateLimitExceeded):
    """Handle rate limit exceeded errors."""
    return PlainTextResponse(
        f"Rate limit exceeded: {exc.detail}",
        status_code=429,
        headers={"Retry-After": "60"}
    )


# Configuration
class Config(BaseModel):
    vespa_url: str = "http://localhost:8080"
    default_limit: int = 10
    max_limit: int = 100
    default_timeout: int = 30
    cors_origins: list[str] = Field(default_factory=lambda: os.getenv(
        "CORS_ORIGINS",
        "http://localhost:3000,http://localhost:8080,http://127.0.0.1:3000,http://127.0.0.1:8080"
    ).split(","))
    enable_cors_credentials: bool = Field(default_factory=lambda: os.getenv(
        "CORS_ALLOW_CREDENTIALS", "false"
    ).lower() == "true")


config = Config()

# Global Vespa client
vespa_client: Optional[VespaClient] = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Manage application lifecycle."""
    global vespa_client

    # Startup - use VESPA_URL env var or default
    vespa_url = os.environ.get('VESPA_URL', config.vespa_url)
    logger.info(f"Initializing Vespa client with URL: {vespa_url}")
    vespa_client = VespaClient(vespa_url)

    if vespa_client.health_check():
        logger.info("Connected to Vespa successfully")
    else:
        logger.warning("Vespa health check failed - service may not be ready")

    yield

    # Shutdown
    logger.info("Shutting down...")


# Create FastAPI app
app = FastAPI(
    title="Offline Web Snapshot API",
    description="REST API for querying offline web snapshots",
    version="1.0.0",
    lifespan=lifespan
)

# Add state to app for limiter
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

# API v1 router
api_v1 = APIRouter(prefix="/v1")

# Legacy router (for backward compatibility during transition)
api_legacy = APIRouter()

# Add CORS middleware - restrict origins in production
app.add_middleware(
    CORSMiddleware,
    allow_origins=config.cors_origins,
    allow_credentials=config.enable_cors_credentials,
    allow_methods=["GET", "POST", "DELETE"],
    allow_headers=["X-API-Key", "Content-Type", "Authorization"],
    expose_headers=["X-RateLimit-Limit", "X-RateLimit-Remaining", "X-RateLimit-Reset"],
)


@app.middleware("http")
async def add_correlation_id(request: Request, call_next):
    """Add correlation ID for request tracing."""
    correlation_id = request.headers.get("X-Correlation-ID", str(uuid4()))
    request.state.correlation_id = correlation_id
    response = await call_next(request)
    response.headers["X-Correlation-ID"] = correlation_id
    return response


# Correlation ID dependency
async def get_correlation_id(request: Request) -> str:
    """Get the correlation ID for the current request."""
    return getattr(request.state, 'correlation_id', str(uuid4()))

# Mount static files and serve UI
STATIC_DIR = Path(__file__).parent / "static"
if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


# Serve web UI at root
@app.get("/", response_class=HTMLResponse)
async def serve_ui():
    """Serve the web search UI."""
    ui_path = STATIC_DIR / "index.html"
    if ui_path.exists():
        return HTMLResponse(content=ui_path.read_text(), status_code=200)
    return HTMLResponse(content="<h1>Web Snapshot Search</h1><p>UI not found. Use /search endpoint.</p>", status_code=200)


@app.get("/viewer.html", response_class=HTMLResponse)
async def serve_viewer():
    """Serve the document viewer UI."""
    viewer_path = STATIC_DIR / "viewer.html"
    if viewer_path.exists():
        return HTMLResponse(content=viewer_path.read_text(), status_code=200)
    raise HTTPException(status_code=404, detail="Viewer not found")


# Request/Response models
class TextSearchRequest(BaseModel):
    """Text search request."""
    query: str = Field(..., min_length=1, max_length=1000)
    limit: int = Field(default=10, ge=1, le=100)
    offset: int = Field(default=0, ge=0)
    domains: Optional[list[str]] = Field(default=None)
    language: Optional[str] = Field(default=None)
    ranking: str = Field(default="text-search")


class SemanticSearchRequest(BaseModel):
    """Semantic search request."""
    query_embedding: list[float] = Field(..., min_length=384, max_length=384)
    limit: int = Field(default=10, ge=1, le=100)
    approximate: bool = Field(default=True)


class HybridSearchRequest(BaseModel):
    """Hybrid search request."""
    query: str = Field(..., min_length=1, max_length=1000)
    query_embedding: list[float] = Field(..., min_length=384, max_length=384)
    limit: int = Field(default=10, ge=1, le=100)
    domains: Optional[list[str]] = Field(default=None)


class DocumentResponse(BaseModel):
    """Single document response."""
    id: str
    url: str
    title: str
    content: str
    domain: str
    score: float
    crawl_date: int
    language: Optional[str] = None


class SearchResultsResponse(BaseModel):
    """Search results response."""
    query: str
    results: list[DocumentResponse]
    total: int
    took_ms: int
    coverage: float


class StatsResponse(BaseModel):
    """Index statistics response."""
    total_documents: int
    status: str
    error: Optional[str] = None


# Dependency
def get_vespa() -> VespaClient:
    """Get Vespa client dependency."""
    if vespa_client is None:
        raise HTTPException(status_code=503, detail="Vespa client not initialized")
    return vespa_client


# Health check (unauthenticated - for load balancers)
@app.get("/health")
@limiter.limit("100/minute")
async def health(request: Request):
    """Health check endpoint."""
    return {"status": "healthy"}


@app.get("/ready")
@limiter.limit("60/minute")
async def ready(request: Request, vespa: VespaClient = Depends(get_vespa)):
    """Readiness check endpoint."""
    if vespa.health_check():
        return {"status": "ready"}
    raise HTTPException(status_code=503, detail="Vespa not ready")


# Text search
@app.get("/search", response_model=SearchResultsResponse)
@limiter.limit(SEARCH_RATE_LIMIT)
async def search_get(
    request: Request,
    q: str = Query(..., min_length=1, description="Search query"),
    limit: int = Query(default=10, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    domain: Optional[str] = Query(default=None, description="Filter by domain"),
    language: Optional[str] = Query(default=None, description="Filter by language"),
    ranking: str = Query(default="text-search"),
    vespa: VespaClient = Depends(get_vespa),
    api_key: str = Depends(require_auth)
):
    """
    Text search using BM25 ranking.

    Example:
        GET /search?q=machine+learning&limit=10&domain=stackoverflow.com
    """
    logger.info(f"Search request: q={q}, limit={limit}, offset={offset}, domain={domain}")
    SEARCH_COUNT.labels(type='text').inc()
    start_time = time.time()

    domains = [domain] if domain else None
    response = vespa.search(
        query=q,
        ranking=ranking,
        limit=limit,
        offset=offset,
        domains=domains,
        language=language
    )

    SEARCH_LATENCY.observe(time.time() - start_time)

    return SearchResultsResponse(
        query=response.query,
        results=[
            DocumentResponse(
                id=r.id,
                url=r.url,
                title=r.title,
                content=r.content,
                domain=r.domain,
                score=r.score,
                crawl_date=r.crawl_date,
                language=r.language
            )
            for r in response.results
        ],
        total=response.total_hits,
        took_ms=response.took_ms,
        coverage=response.coverage
    )


@app.post("/search/text", response_model=SearchResultsResponse)
@limiter.limit(SEARCH_RATE_LIMIT)
async def search_text(
    request: Request,
    body: TextSearchRequest,
    vespa: VespaClient = Depends(get_vespa),
    api_key: str = Depends(require_auth)
):
    """
    Text search with full options.

    Supports domain filtering, language filtering, and ranking profile selection.
    """
    SEARCH_COUNT.labels(type='text').inc()
    start_time = time.time()

    response = vespa.search(
        query=body.query,
        ranking=body.ranking,
        limit=body.limit,
        offset=body.offset,
        domains=body.domains,
        language=body.language
    )

    SEARCH_LATENCY.observe(time.time() - start_time)

    return SearchResultsResponse(
        query=response.query,
        results=[
            DocumentResponse(
                id=r.id,
                url=r.url,
                title=r.title,
                content=r.content,
                domain=r.domain,
                score=r.score,
                crawl_date=r.crawl_date,
                language=r.language
            )
            for r in response.results
        ],
        total=response.total_hits,
        took_ms=response.took_ms,
        coverage=response.coverage
    )


@app.post("/search/semantic", response_model=SearchResultsResponse)
@limiter.limit(SEARCH_RATE_LIMIT)
async def search_semantic(
    request: Request,
    body: SemanticSearchRequest,
    vespa: VespaClient = Depends(get_vespa),
    api_key: str = Depends(require_auth)
):
    """
    Semantic vector search.

    Finds documents semantically similar to the query embedding.
    Requires a pre-computed embedding vector (384 dimensions).
    """
    SEARCH_COUNT.labels(type='semantic').inc()
    start_time = time.time()

    response = vespa.vector_search(
        query_embedding=body.query_embedding,
        limit=body.limit,
        approximate=body.approximate
    )

    SEARCH_LATENCY.observe(time.time() - start_time)

    return SearchResultsResponse(
        query=response.query,
        results=[
            DocumentResponse(
                id=r.id,
                url=r.url,
                title=r.title,
                content=r.content,
                domain=r.domain,
                score=r.score,
                crawl_date=r.crawl_date,
                language=r.language
            )
            for r in response.results
        ],
        total=response.total_hits,
        took_ms=response.took_ms,
        coverage=response.coverage
    )


@app.post("/search/hybrid", response_model=SearchResultsResponse)
@limiter.limit(SEARCH_RATE_LIMIT)
async def search_hybrid(
    request: Request,
    body: HybridSearchRequest,
    vespa: VespaClient = Depends(get_vespa),
    api_key: str = Depends(require_auth)
):
    """
    Hybrid search combining text and vector search.

    Provides the best results by combining keyword matching
    with semantic similarity.
    """
    SEARCH_COUNT.labels(type='hybrid').inc()
    start_time = time.time()

    response = vespa.hybrid_search(
        query=body.query,
        query_embedding=body.query_embedding,
        limit=body.limit,
        domains=body.domains
    )

    SEARCH_LATENCY.observe(time.time() - start_time)

    return SearchResultsResponse(
        query=response.query,
        results=[
            DocumentResponse(
                id=r.id,
                url=r.url,
                title=r.title,
                content=r.content,
                domain=r.domain,
                score=r.score,
                crawl_date=r.crawl_date,
                language=r.language
            )
            for r in response.results
        ],
        total=response.total_hits,
        took_ms=response.took_ms,
        coverage=response.coverage
    )


# Document operations
@app.get("/documents/{doc_id}", response_model=DocumentResponse)
@limiter.limit(SEARCH_RATE_LIMIT)
async def get_document(
    request: Request,
    doc_id: str,
    vespa: VespaClient = Depends(get_vespa),
    api_key: str = Depends(require_auth)
):
    """Get a document by ID."""
    doc = vespa.get_document(doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")

    fields = doc.get('fields', {})
    return DocumentResponse(
        id=doc_id,
        url=fields.get('url', ''),
        title=fields.get('title', ''),
        content=fields.get('content', ''),
        domain=fields.get('domain', ''),
        score=1.0,
        crawl_date=fields.get('crawl_date', 0),
        language=fields.get('language')
    )


@app.delete("/documents/{doc_id}")
@limiter.limit(ADMIN_RATE_LIMIT)
async def delete_document(
    request: Request,
    doc_id: str,
    vespa: VespaClient = Depends(get_vespa),
    api_key: str = Depends(require_auth)
):
    """Delete a document by ID (admin only)."""
    if not check_delete_permission(api_key):
        raise HTTPException(status_code=403, detail="Admin privileges required for deletion")

    if vespa.delete_document(doc_id):
        return {"status": "deleted", "id": doc_id}
    raise HTTPException(status_code=500, detail="Failed to delete document")


# Statistics
@app.get("/stats", response_model=StatsResponse)
@limiter.limit(SEARCH_RATE_LIMIT)
async def get_stats(
    request: Request,
    vespa: VespaClient = Depends(get_vespa),
    api_key: str = Depends(require_auth)
):
    """Get index statistics."""
    stats = vespa.get_stats()
    return StatsResponse(**stats)


@app.get("/domains")
@limiter.limit(SEARCH_RATE_LIMIT)
async def list_domains(
    request: Request,
    vespa: VespaClient = Depends(get_vespa),
    api_key: str = Depends(require_auth)
):
    """List all indexed domains (top 100 by document count)."""
    # This would require a separate aggregation query
    # For now, return a placeholder
    return {
        "domains": [],
        "message": "Domain listing requires additional configuration"
    }


# Metrics (unauthenticated - for monitoring systems)
@app.get("/metrics", response_class=PlainTextResponse)
@limiter.limit("60/minute")
async def metrics(request: Request):
    """Prometheus metrics endpoint."""
    return generate_latest()


# ===============================
# API v1 Routes (versioned)
# ===============================

# Include a v1 prefix redirect - all the above routes work at both /
# and /v1/ for backward compatibility during migration
# This creates aliases for all endpoints under /v1/

@app.get("/v1/health")
@limiter.limit("100/minute")
async def health_v1(request: Request):
    """Health check endpoint (v1)."""
    return await health(request)


@app.get("/v1/ready")
@limiter.limit("60/minute")
async def ready_v1(request: Request, vespa: VespaClient = Depends(get_vespa)):
    """Readiness check endpoint (v1)."""
    return await ready(request, vespa)


@app.get("/v1/search", response_model=SearchResultsResponse)
@limiter.limit(SEARCH_RATE_LIMIT)
async def search_get_v1(
    request: Request,
    q: str = Query(..., min_length=1, description="Search query"),
    limit: int = Query(default=10, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    domain: Optional[str] = Query(default=None, description="Filter by domain"),
    language: Optional[str] = Query(default=None, description="Filter by language"),
    ranking: str = Query(default="text-search"),
    vespa: VespaClient = Depends(get_vespa),
    api_key: str = Depends(require_auth)
):
    """Text search using BM25 ranking (v1)."""
    return await search_get(request, q, limit, offset, domain, language, ranking, vespa, api_key)


@app.post("/v1/search/text", response_model=SearchResultsResponse)
@limiter.limit(SEARCH_RATE_LIMIT)
async def search_text_v1(
    request: Request,
    body: TextSearchRequest,
    vespa: VespaClient = Depends(get_vespa),
    api_key: str = Depends(require_auth)
):
    """Text search with full options (v1)."""
    return await search_text(request, body, vespa, api_key)


@app.post("/v1/search/semantic", response_model=SearchResultsResponse)
@limiter.limit(SEARCH_RATE_LIMIT)
async def search_semantic_v1(
    request: Request,
    body: SemanticSearchRequest,
    vespa: VespaClient = Depends(get_vespa),
    api_key: str = Depends(require_auth)
):
    """Semantic vector search (v1)."""
    return await search_semantic(request, body, vespa, api_key)


@app.post("/v1/search/hybrid", response_model=SearchResultsResponse)
@limiter.limit(SEARCH_RATE_LIMIT)
async def search_hybrid_v1(
    request: Request,
    body: HybridSearchRequest,
    vespa: VespaClient = Depends(get_vespa),
    api_key: str = Depends(require_auth)
):
    """Hybrid search combining text and vector search (v1)."""
    return await search_hybrid(request, body, vespa, api_key)


@app.get("/v1/documents/{doc_id}", response_model=DocumentResponse)
@limiter.limit(SEARCH_RATE_LIMIT)
async def get_document_v1(
    request: Request,
    doc_id: str,
    vespa: VespaClient = Depends(get_vespa),
    api_key: str = Depends(require_auth)
):
    """Get a document by ID (v1)."""
    return await get_document(request, doc_id, vespa, api_key)


@app.delete("/v1/documents/{doc_id}")
@limiter.limit(ADMIN_RATE_LIMIT)
async def delete_document_v1(
    request: Request,
    doc_id: str,
    vespa: VespaClient = Depends(get_vespa),
    api_key: str = Depends(require_auth)
):
    """Delete a document by ID (v1)."""
    return await delete_document(request, doc_id, vespa, api_key)


@app.get("/v1/stats", response_model=StatsResponse)
@limiter.limit(SEARCH_RATE_LIMIT)
async def get_stats_v1(
    request: Request,
    vespa: VespaClient = Depends(get_vespa),
    api_key: str = Depends(require_auth)
):
    """Get index statistics (v1)."""
    return await get_stats(request, vespa, api_key)


@app.get("/v1/domains")
@limiter.limit(SEARCH_RATE_LIMIT)
async def list_domains_v1(
    request: Request,
    vespa: VespaClient = Depends(get_vespa),
    api_key: str = Depends(require_auth)
):
    """List all indexed domains (v1)."""
    return await list_domains(request, vespa, api_key)


@app.get("/v1/metrics", response_class=PlainTextResponse)
@limiter.limit("60/minute")
async def metrics_v1(request: Request):
    """Prometheus metrics endpoint (v1)."""
    return await metrics(request)


def main():
    """Run the API server."""
    import uvicorn
    import argparse
    import os

    parser = argparse.ArgumentParser(description="Run the Offline Web Snapshot API")
    parser.add_argument("--host", default="0.0.0.0", help="Host to bind to")
    parser.add_argument("--port", type=int, default=8080, help="Port to bind to")
    parser.add_argument("--vespa-url", default="http://localhost:19080", help="Vespa URL")
    parser.add_argument("--reload", action="store_true", help="Enable auto-reload")
    parser.add_argument("--ssl-certfile", help="Path to SSL certificate file")
    parser.add_argument("--ssl-keyfile", help="Path to SSL private key file")
    parser.add_argument("--ssl-ca-certs", help="Path to SSL CA certificates (for client auth)")

    args = parser.parse_args()

    # Set env var so lifespan can read it
    os.environ['VESPA_URL'] = args.vespa_url
    config.vespa_url = args.vespa_url

    # Build uvicorn kwargs
    uvicorn_kwargs = {
        "host": args.host,
        "port": args.port,
        "reload": args.reload
    }

    # Add TLS configuration if provided
    if args.ssl_certfile and args.ssl_keyfile:
        uvicorn_kwargs["ssl_certfile"] = args.ssl_certfile
        uvicorn_kwargs["ssl_keyfile"] = args.ssl_keyfile

        if args.ssl_ca_certs:
            uvicorn_kwargs["ssl_ca_certs"] = args.ssl_ca_certs
            uvicorn_kwargs["ssl_cert_reqs"] = 2  # ssl.CERT_REQUIRED

    uvicorn.run(
        "src.search.api:app",
        **uvicorn_kwargs
    )


if __name__ == "__main__":
    main()

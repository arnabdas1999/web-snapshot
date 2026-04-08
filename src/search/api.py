"""
Search API for Offline Web Snapshot

FastAPI-based REST API for querying the offline web snapshot.
"""

import logging
import time
from typing import Optional
from contextlib import asynccontextmanager

from pathlib import Path

from fastapi import FastAPI, HTTPException, Query, Depends
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import HTMLResponse, PlainTextResponse
from pydantic import BaseModel, Field
from prometheus_client import Counter, Histogram, generate_latest, REGISTRY

from .vespa_client import VespaClient, SearchResponse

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


# Configuration
class Config(BaseModel):
    vespa_url: str = "http://localhost:8080"
    default_limit: int = 10
    max_limit: int = 100
    default_timeout: int = 30


config = Config()

# Global Vespa client
vespa_client: Optional[VespaClient] = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Manage application lifecycle."""
    global vespa_client

    # Startup - use VESPA_URL env var or default
    import os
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

# Add CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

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


# Health check
@app.get("/health")
async def health():
    """Health check endpoint."""
    return {"status": "healthy"}


@app.get("/ready")
async def ready(vespa: VespaClient = Depends(get_vespa)):
    """Readiness check endpoint."""
    if vespa.health_check():
        return {"status": "ready"}
    raise HTTPException(status_code=503, detail="Vespa not ready")


# Text search
@app.get("/search", response_model=SearchResultsResponse)
async def search_get(
    q: str = Query(..., min_length=1, description="Search query"),
    limit: int = Query(default=10, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    domain: Optional[str] = Query(default=None, description="Filter by domain"),
    language: Optional[str] = Query(default=None, description="Filter by language"),
    ranking: str = Query(default="text-search"),
    vespa: VespaClient = Depends(get_vespa)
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
async def search_text(
    request: TextSearchRequest,
    vespa: VespaClient = Depends(get_vespa)
):
    """
    Text search with full options.

    Supports domain filtering, language filtering, and ranking profile selection.
    """
    SEARCH_COUNT.labels(type='text').inc()
    start_time = time.time()

    response = vespa.search(
        query=request.query,
        ranking=request.ranking,
        limit=request.limit,
        offset=request.offset,
        domains=request.domains,
        language=request.language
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
async def search_semantic(
    request: SemanticSearchRequest,
    vespa: VespaClient = Depends(get_vespa)
):
    """
    Semantic vector search.

    Finds documents semantically similar to the query embedding.
    Requires a pre-computed embedding vector (384 dimensions).
    """
    SEARCH_COUNT.labels(type='semantic').inc()
    start_time = time.time()

    response = vespa.vector_search(
        query_embedding=request.query_embedding,
        limit=request.limit,
        approximate=request.approximate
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
async def search_hybrid(
    request: HybridSearchRequest,
    vespa: VespaClient = Depends(get_vespa)
):
    """
    Hybrid search combining text and vector search.

    Provides the best results by combining keyword matching
    with semantic similarity.
    """
    SEARCH_COUNT.labels(type='hybrid').inc()
    start_time = time.time()

    response = vespa.hybrid_search(
        query=request.query,
        query_embedding=request.query_embedding,
        limit=request.limit,
        domains=request.domains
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
async def get_document(
    doc_id: str,
    vespa: VespaClient = Depends(get_vespa)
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
async def delete_document(
    doc_id: str,
    vespa: VespaClient = Depends(get_vespa)
):
    """Delete a document by ID."""
    if vespa.delete_document(doc_id):
        return {"status": "deleted", "id": doc_id}
    raise HTTPException(status_code=500, detail="Failed to delete document")


# Statistics
@app.get("/stats", response_model=StatsResponse)
async def get_stats(vespa: VespaClient = Depends(get_vespa)):
    """Get index statistics."""
    stats = vespa.get_stats()
    return StatsResponse(**stats)


@app.get("/domains")
async def list_domains(vespa: VespaClient = Depends(get_vespa)):
    """List all indexed domains (top 100 by document count)."""
    # This would require a separate aggregation query
    # For now, return a placeholder
    return {
        "domains": [],
        "message": "Domain listing requires additional configuration"
    }


# Metrics
@app.get("/metrics", response_class=PlainTextResponse)
async def metrics():
    """Prometheus metrics endpoint."""
    return generate_latest()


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

    args = parser.parse_args()

    # Set env var so lifespan can read it
    os.environ['VESPA_URL'] = args.vespa_url
    config.vespa_url = args.vespa_url

    uvicorn.run(
        "src.search.api:app",
        host=args.host,
        port=args.port,
        reload=args.reload
    )


if __name__ == "__main__":
    main()

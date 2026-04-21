"""
Embedding Service API

FastAPI service for generating text/document embeddings.
Used by the ingestion pipeline and can be run standalone.
"""

import logging
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from .encoder import EmbeddingEncoder, DocumentEmbedder

logger = logging.getLogger(__name__)

# Global encoder instance
_encoder: Optional[EmbeddingEncoder] = None
_document_embedder: Optional[DocumentEmbedder] = None


class EmbedTextRequest(BaseModel):
    """Request to embed a single text."""
    text: str = Field(..., min_length=1, max_length=100000, description="Text to embed")
    model: Optional[str] = Field(default=None, description="Model name (uses default if not specified)")


class EmbedBatchRequest(BaseModel):
    """Request to embed multiple texts."""
    texts: list[str] = Field(..., min_length=1, max_length=1000, description="List of texts to embed")
    model: Optional[str] = Field(default=None, description="Model name (uses default if not specified)")


class EmbedDocumentRequest(BaseModel):
    """Request to embed a document."""
    title: str = Field(default="", description="Document title")
    content: str = Field(..., min_length=1, description="Document content")
    model: Optional[str] = Field(default=None, description="Model name (uses default if not specified)")


class EmbedDocumentsRequest(BaseModel):
    """Request to embed multiple documents."""
    documents: list[dict] = Field(..., min_length=1, max_length=100, description="List of documents")
    model: Optional[str] = Field(default=None, description="Model name (uses default if not specified)")


class EmbeddingResponse(BaseModel):
    """Response containing embedding."""
    embedding: list[float] = Field(..., description="Embedding vector")
    model: str = Field(..., description="Model used")
    dimensions: int = Field(..., description="Embedding dimensions")
    truncated: bool = Field(default=False, description="Whether text was truncated")


class BatchEmbeddingResponse(BaseModel):
    """Response containing multiple embeddings."""
    embeddings: list[list[float]] = Field(..., description="List of embedding vectors")
    model: str = Field(..., description="Model used")
    dimensions: int = Field(..., description="Embedding dimensions")
    count: int = Field(..., description="Number of embeddings")


class HealthResponse(BaseModel):
    """Health check response."""
    status: str
    model: str
    dimensions: int


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Lifespan context manager for startup/shutdown."""
    global _encoder, _document_embedder

    # Startup
    logger.info("Loading embedding model...")
    _encoder = EmbeddingEncoder()
    _document_embedder = DocumentEmbedder()
    logger.info(f"Model loaded: {_encoder.model_name} ({_encoder.dim} dimensions)")

    yield

    # Shutdown
    logger.info("Shutting down embedding service...")


app = FastAPI(
    title="Embedding Service",
    description="Generate text and document embeddings for the Web Snapshot service",
    version="1.0.0",
    lifespan=lifespan
)


@app.get("/health", response_model=HealthResponse)
async def health_check():
    """Health check endpoint."""
    if _encoder is None:
        raise HTTPException(status_code=503, detail="Model not loaded")

    return HealthResponse(
        status="healthy",
        model=_encoder.model_name,
        dimensions=_encoder.dim
    )


@app.post("/embed", response_model=EmbeddingResponse)
async def embed_text(request: EmbedTextRequest):
    """Generate embedding for a single text."""
    try:
        encoder = _encoder
        if request.model and request.model != _encoder.model_name:
            encoder = EmbeddingEncoder(model_name=request.model)

        result = encoder.encode(request.text)

        return EmbeddingResponse(
            embedding=result.embedding,
            model=result.model,
            dimensions=result.dim,
            truncated=result.truncated
        )
    except Exception as e:
        logger.error(f"Embedding error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/embed/batch", response_model=BatchEmbeddingResponse)
async def embed_batch(request: EmbedBatchRequest):
    """Generate embeddings for multiple texts."""
    try:
        encoder = _encoder
        if request.model and request.model != _encoder.model_name:
            encoder = EmbeddingEncoder(model_name=request.model)

        results = encoder.encode_batch(request.texts, show_progress=False)

        return BatchEmbeddingResponse(
            embeddings=[r.embedding for r in results],
            model=encoder.model_name,
            dimensions=encoder.dim,
            count=len(results)
        )
    except Exception as e:
        logger.error(f"Batch embedding error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/embed/document", response_model=EmbeddingResponse)
async def embed_document(request: EmbedDocumentRequest):
    """Generate embedding for a document (title + content)."""
    try:
        embedder = _document_embedder
        if request.model and request.model != _document_embedder.encoder.model_name:
            embedder = DocumentEmbedder(model_name=request.model)

        embedding = embedder.embed_document({
            "title": request.title,
            "content": request.content
        })

        return EmbeddingResponse(
            embedding=embedding,
            model=embedder.encoder.model_name,
            dimensions=embedder.encoder.dim,
            truncated=False
        )
    except Exception as e:
        logger.error(f"Document embedding error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/embed/documents", response_model=BatchEmbeddingResponse)
async def embed_documents(request: EmbedDocumentsRequest):
    """Generate embeddings for multiple documents."""
    try:
        embedder = _document_embedder
        if request.model and request.model != _document_embedder.encoder.model_name:
            embedder = DocumentEmbedder(model_name=request.model)

        embeddings = embedder.embed_documents(request.documents, show_progress=False)

        return BatchEmbeddingResponse(
            embeddings=embeddings,
            model=embedder.encoder.model_name,
            dimensions=embedder.encoder.dim,
            count=len(embeddings)
        )
    except Exception as e:
        logger.error(f"Documents embedding error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/models")
async def list_models():
    """List available embedding models."""
    from .encoder import EMBEDDING_MODELS

    return {
        "models": [
            {
                "name": name,
                "dimensions": config["dim"],
                "max_length": config["max_length"],
                "speed": config["speed"],
                "description": config["description"]
            }
            for name, config in EMBEDDING_MODELS.items()
        ]
    }


if __name__ == "__main__":
    import uvicorn
    import os

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(levelname)s - %(message)s"
    )

    port = int(os.getenv("PORT", "8000"))
    host = os.getenv("HOST", "0.0.0.0")

    uvicorn.run(app, host=host, port=port)

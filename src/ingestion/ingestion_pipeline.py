"""
Production-ready Ingestion Pipeline

Combines all production features:
- Checkpoint/resume capability
- Domain filtering (curation layer)
- PII detection and masking
- Embedding generation
- Input validation
- Structured logging
"""

import logging
import logging.handlers
import hashlib
import json
import os
import re
import sys
import time
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Optional, Iterator
from urllib.parse import urlparse
from uuid import uuid4

import yaml

# Add project root to path
sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from src.curation.domain_filter import DomainFilter, ContentFilter, DomainFilterConfig
from src.curation.pii_detector import PIIDetector, PIIConfig, DocumentPIIProcessor
from src.embeddings.encoder import DocumentEmbedder


# Configure structured logging
def setup_logging(log_level: str = "INFO", log_format: str = "json") -> logging.Logger:
    """Setup structured logging with correlation IDs."""
    logger = logging.getLogger("ingestion")
    logger.setLevel(getattr(logging, log_level.upper()))

    handler = logging.StreamHandler(sys.stdout)

    if log_format == "json":
        formatter = logging.Formatter(
            '%(asctime)s - %(name)s - %(levelname)s - %(message)s'
        )
    else:
        formatter = logging.Formatter(
            '%(asctime)s - %(name)s - %(levelname)s - %(message)s'
        )

    handler.setFormatter(formatter)
    logger.addHandler(handler)

    return logger


logger = setup_logging()


@dataclass
class Document:
    """Valid document for indexing."""
    url: str
    title: str
    content: str
    domain: str
    crawl_date: int
    content_length: int
    language: Optional[str] = None
    embedding: Optional[list[float]] = None
    metadata: Optional[dict] = None


class DocumentValidator:
    """Validate documents before indexing."""

    URL_PATTERN = re.compile(
        r'^https?://'  # http:// or https://
        r'(?:(?:[A-Z0-9](?:[A-Z0-9-]{0,61}[A-Z0-9])?\.)+[A-Z]{2,6}\.?|'  # domain
        r'localhost|'  # localhost
        r'\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})'  # or ip
        r'(?::\d+)?'  # optional port
        r'(?:/?|[/?]\S+)$', re.IGNORECASE
    )

    def __init__(
        self,
        min_title_length: int = 5,
        min_content_length: int = 100,
        max_content_length: int = 10_000_000,
        max_title_length: int = 500
    ):
        self.min_title_length = min_title_length
        self.min_content_length = min_content_length
        self.max_content_length = max_content_length
        self.max_title_length = max_title_length

    def validate(self, document: dict) -> tuple[bool, str]:
        """
        Validate a document.

        Returns:
            Tuple of (is_valid, error_message)
        """
        # Check required fields
        required = ['url', 'title', 'content', 'domain']
        for field in required:
            if field not in document:
                return False, f"Missing required field: {field}"

        url = document.get('url', '')
        title = document.get('title', '')
        content = document.get('content', '')

        # Validate URL
        if not self._is_valid_url(url):
            return False, f"Invalid URL: {url}"

        # Validate domain matches URL
        parsed_domain = urlparse(url).netloc
        if ':' in parsed_domain:
            parsed_domain = parsed_domain.split(':')[0]

        if document.get('domain') != parsed_domain:
            return False, f"Domain mismatch: {document.get('domain')} != {parsed_domain}"

        # Validate title
        if len(title) < self.min_title_length:
            return False, f"Title too short: {len(title)} chars (min {self.min_title_length})"

        if len(title) > self.max_title_length:
            return False, f"Title too long: {len(title)} chars (max {self.max_title_length})"

        # Validate content
        if len(content) < self.min_content_length:
            return False, f"Content too short: {len(content)} chars (min {self.min_content_length})"

        if len(content) > self.max_content_length:
            return False, f"Content too long: {len(content)} chars (max {self.max_content_length})"

        # Check for encoding issues
        try:
            title.encode('utf-8')
            content.encode('utf-8')
        except UnicodeEncodeError as e:
            return False, f"Encoding error: {e}"

        return True, ""

    def _is_valid_url(self, url: str) -> bool:
        """Check if URL is valid."""
        if not url:
            return False
        if not self.URL_PATTERN.match(url):
            return False
        return True


class CheckpointManager:
    """Manage ingestion checkpoints for resumable processing."""

    def __init__(self, checkpoint_dir: str = "data/checkpoints"):
        self.checkpoint_dir = Path(checkpoint_dir)
        self.checkpoint_dir.mkdir(parents=True, exist_ok=True)

    def _get_checkpoint_path(self, job_id: str) -> Path:
        """Get checkpoint file path for a job."""
        return self.checkpoint_dir / f"{job_id}.json"

    def save_checkpoint(
        self,
        job_id: str,
        current_file: str,
        current_offset: int,
        indexed_count: int,
        metadata: Optional[dict] = None
    ):
        """Save checkpoint state."""
        checkpoint = {
            "job_id": job_id,
            "timestamp": time.time(),
            "current_file": current_file,
            "current_offset": current_offset,
            "indexed_count": indexed_count,
            "metadata": metadata or {}
        }

        checkpoint_path = self._get_checkpoint_path(job_id)
        temp_path = checkpoint_path.with_suffix('.tmp')

        with open(temp_path, 'w') as f:
            json.dump(checkpoint, f)

        temp_path.rename(checkpoint_path)
        logger.info(f"Checkpoint saved: {checkpoint_path}")

    def load_checkpoint(self, job_id: str) -> Optional[dict]:
        """Load checkpoint state."""
        checkpoint_path = self._get_checkpoint_path(job_id)

        if not checkpoint_path.exists():
            return None

        with open(checkpoint_path, 'r') as f:
            return json.load(f)

    def list_checkpoints(self) -> list[dict]:
        """List all checkpoints."""
        checkpoints = []
        for checkpoint_file in self.checkpoint_dir.glob("*.json"):
            with open(checkpoint_file, 'r') as f:
                checkpoints.append(json.load(f))
        return checkpoints

    def delete_checkpoint(self, job_id: str):
        """Delete a checkpoint."""
        checkpoint_path = self._get_checkpoint_path(job_id)
        if checkpoint_path.exists():
            checkpoint_path.unlink()


class IngestionPipeline:
    """
    Production ingestion pipeline with all features enabled.

    Features:
    - Checkpoint/resume
    - Domain filtering
    - PII detection/masking
    - Embedding generation
    - Input validation
    - Structured logging
    """

    def __init__(
        self,
        vespa_client,
        checkpoint_manager: Optional[CheckpointManager] = None,
        domain_filter: Optional[DomainFilter] = None,
        content_filter: Optional[ContentFilter] = None,
        pii_processor: Optional[DocumentPIIProcessor] = None,
        document_embedder: Optional[DocumentEmbedder] = None,
        validator: Optional[DocumentValidator] = None,
        generate_embeddings: bool = False,
        checkpoint_interval: int = 100
    ):
        """
        Initialize ingestion pipeline.

        Args:
            vespa_client: Vespa client for indexing
            checkpoint_manager: Checkpoint manager for resumable processing
            domain_filter: Domain filter for curation
            content_filter: Content filter for quality control
            pii_processor: PII processor for data masking
            document_embedder: Embedder for generating embeddings
            validator: Document validator
            generate_embeddings: Whether to generate embeddings
            checkpoint_interval: Save checkpoint every N documents
        """
        self.vespa_client = vespa_client
        self.checkpoint_manager = checkpoint_manager or CheckpointManager()
        self.domain_filter = domain_filter
        self.content_filter = content_filter
        self.pii_processor = pii_processor
        self.document_embedder = document_embedder
        self.validator = validator or DocumentValidator()
        self.generate_embeddings = generate_embeddings
        self.checkpoint_interval = checkpoint_interval

        # Statistics
        self.stats = {
            "processed": 0,
            "indexed": 0,
            "filtered_domain": 0,
            "filtered_content": 0,
            "filtered_validation": 0,
            "pii_masked": 0,
            "embedding_errors": 0,
            "index_errors": 0
        }

    def _should_process_document(self, document: dict) -> tuple[bool, str]:
        """
        Check if document should be processed based on filters.

        Returns:
            Tuple of (should_process, reason)
        """
        # Domain filter
        if self.domain_filter:
            result = self.domain_filter.check(document.get('url', ''))
            if not result.allowed:
                self.stats["filtered_domain"] += 1
                return False, f"Domain filtered: {result.reason}"

        # Content filter
        if self.content_filter:
            allowed, reason = self.content_filter.check(document)
            if not allowed:
                self.stats["filtered_content"] += 1
                return False, f"Content filtered: {reason}"

        # Validation
        is_valid, error = self.validator.validate(document)
        if not is_valid:
            self.stats["filtered_validation"] += 1
            return False, f"Validation failed: {error}"

        return True, ""

    def _process_document(self, document: dict) -> Optional[dict]:
        """
        Process a document through all transformations.

        Returns:
            Processed document or None if should be skipped
        """
        # Check if should process
        should_process, reason = self._should_process_document(document)
        if not should_process:
            logger.debug(f"Skipping document: {reason}")
            return None

        # PII masking
        if self.pii_processor:
            document = self.pii_processor.process(document)
            if document.get('title_pii_masked') or document.get('content_pii_masked'):
                self.stats["pii_masked"] += 1
                logger.debug(f"PII masked in document: {document.get('url', '')}")

        # Generate embedding
        embedding = None
        if self.generate_embeddings and self.document_embedder:
            try:
                embedding = self.document_embedder.embed_document(document)
            except Exception as e:
                self.stats["embedding_errors"] += 1
                logger.warning(f"Failed to generate embedding: {e}")
                # Continue without embedding

        # Create final document
        processed = {
            'url': document['url'],
            'title': document['title'],
            'content': document['content'],
            'domain': document['domain'],
            'crawl_date': document.get('crawl_date', int(time.time())),
            'content_length': len(document['content']),
            'language': document.get('language'),
        }

        if embedding:
            processed['embedding'] = embedding

        return processed

    def _index_document(self, document: dict) -> bool:
        """Index a processed document."""
        try:
            if self.vespa_client.index_document(document):
                return True
            else:
                self.stats["index_errors"] += 1
                return False
        except Exception as e:
            self.stats["index_errors"] += 1
            logger.error(f"Indexing error: {e}")
            return False

    def process_and_index(
        self,
        documents: Iterator[dict],
        job_id: Optional[str] = None,
        resume_from_checkpoint: bool = True
    ) -> dict:
        """
        Process and index documents.

        Args:
            documents: Iterator of document dicts
            job_id: Unique job ID for checkpointing
            resume_from_checkpoint: Whether to resume from checkpoint

        Returns:
            Statistics dict
        """
        job_id = job_id or f"ingestion_{uuid4().hex[:8]}"
        logger.info(f"Starting ingestion job: {job_id}")

        # Load checkpoint if resuming
        checkpoint = None
        if resume_from_checkpoint:
            checkpoint = self.checkpoint_manager.load_checkpoint(job_id)
            if checkpoint:
                logger.info(f"Resuming from checkpoint: {checkpoint}")

        # Process documents
        indexed_since_checkpoint = 0
        total_indexed = checkpoint["indexed_count"] if checkpoint else 0
        files_to_skip = set()

        if checkpoint:
            files_to_skip.add(checkpoint["current_file"])

        for doc in documents:
            self.stats["processed"] += 1

            # Skip already processed files if resuming
            if checkpoint and doc.get('source_file') in files_to_skip:
                continue

            # Process document
            processed = self._process_document(doc)
            if processed is None:
                continue

            # Index document
            if self._index_document(processed):
                self.stats["indexed"] += 1
                total_indexed += 1
                indexed_since_checkpoint += 1

            # Save checkpoint periodically
            if indexed_since_checkpoint >= self.checkpoint_interval:
                self.checkpoint_manager.save_checkpoint(
                    job_id=job_id,
                    current_file=doc.get('source_file', 'unknown'),
                    current_offset=self.stats["processed"],
                    indexed_count=total_indexed,
                    metadata=dict(self.stats)
                )
                indexed_since_checkpoint = 0

            # Log progress periodically
            if self.stats["processed"] % 1000 == 0:
                logger.info(f"Progress: {self.stats}")

        # Final checkpoint
        self.checkpoint_manager.save_checkpoint(
            job_id=job_id,
            current_file="complete",
            current_offset=self.stats["processed"],
            indexed_count=total_indexed,
            metadata=dict(self.stats)
        )

        logger.info(f"Ingestion complete: {self.stats}")
        return dict(self.stats)


def create_pipeline_from_config(
    vespa_client,
    config_path: str = "config/curation.yaml",
    generate_embeddings: bool = False,
    embedding_model: str = "all-MiniLM-L6-v2"
) -> IngestionPipeline:
    """
    Create an ingestion pipeline from configuration file.

    Args:
        vespa_client: Vespa client
        config_path: Path to curation config
        generate_embeddings: Whether to generate embeddings
        embedding_model: Model to use for embeddings

    Returns:
        Configured IngestionPipeline
    """
    config = {}
    if Path(config_path).exists():
        with open(config_path, 'r') as f:
            config = yaml.safe_load(f)

    # Domain filter
    domain_config = DomainFilterConfig(
        whitelist=config.get('whitelist', []),
        blacklist=config.get('blacklist', []),
        allow_subdomains=config.get('allow_subdomains', True),
        case_sensitive=config.get('case_sensitive', False)
    )
    domain_filter = DomainFilter(domain_config) if (config.get('whitelist') or config.get('blacklist')) else None

    # Content filter
    content_config = config.get('content', {})
    content_filter = ContentFilter(
        blocked_keywords=content_config.get('blocked_keywords', []),
        min_content_length=content_config.get('min_length', 100),
        max_content_length=content_config.get('max_length', 10_000_000),
        blocked_content_types=content_config.get('blocked_content_types', []),
        require_title=content_config.get('require_title', True)
    ) if content_config else None

    # PII processor
    pii_config = config.get('pii', {})
    if pii_config.get('enabled', False):
        pii_cfg = PIIConfig(
            mask_emails=pii_config.get('mask_emails', True),
            mask_phones=pii_config.get('mask_phones', True),
            mask_ssn=pii_config.get('mask_ssn', True),
            mask_credit_cards=pii_config.get('mask_credit_cards', True),
            mask_ips=pii_config.get('mask_ips', False),
            mask_dates=pii_config.get('mask_dates', False),
            mask_names=pii_config.get('mask_names', False),
            replacement=pii_config.get('replacement', '[REDACTED]'),
            min_confidence=pii_config.get('min_confidence', 0.8)
        )
        pii_processor = DocumentPIIProcessor(config=pii_cfg)
    else:
        pii_processor = None

    # Embedder
    document_embedder = None
    if generate_embeddings:
        document_embedder = DocumentEmbedder(model_name=embedding_model)

    return IngestionPipeline(
        vespa_client=vespa_client,
        domain_filter=domain_filter,
        content_filter=content_filter,
        pii_processor=pii_processor,
        document_embedder=document_embedder,
        generate_embeddings=generate_embeddings
    )


if __name__ == "__main__":
    # Example usage
    import argparse

    parser = argparse.ArgumentParser(description="Production Ingestion Pipeline")
    parser.add_argument("--config", default="config/curation.yaml", help="Config file")
    parser.add_argument("--embeddings", action="store_true", help="Generate embeddings")
    parser.add_argument("--embedding-model", default="all-MiniLM-L6-v2", help="Embedding model")

    args = parser.parse_args()

    print(f"Creating pipeline with config: {args.config}")
    print(f"Embeddings: {args.embeddings}")
    if args.embeddings:
        print(f"Model: {args.embedding_model}")

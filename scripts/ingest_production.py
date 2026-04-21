#!/usr/bin/env python
"""
Production ingestion script for Offline Web Snapshot.

Features:
- Checkpoint/resume support
- Domain filtering
- PII detection and masking
- Embedding generation
- Input validation
- Structured logging with progress tracking

Usage:
    # Basic usage
    python scripts/ingest_production.py --category programming --limit 1000

    # With embeddings
    python scripts/ingest_production.py --category programming --limit 1000 --embeddings

    # Resume from checkpoint
    python scripts/ingest_production.py --category programming --limit 1000 --resume --job-id my-job-123

    # Specific domains
    python scripts/ingest_production.py --domains "stackoverflow.com,github.com" --limit 1000
"""

import argparse
import logging
import sys
import time
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).parent.parent))

from src.ingestion.download import CommonCrawlDownloader
from src.ingestion.parser import WETParser, WARCParser
from src.ingestion.ingestion_pipeline import (
    IngestionPipeline,
    CheckpointManager,
    create_pipeline_from_config,
    setup_logging
)
from src.search.vespa_client import VespaClient
from src.curation.domain_filter import DomainFilter, DomainFilterConfig

logger = logging.getLogger("ingestion")


# High-quality domains for different categories
QUALITY_DOMAINS = {
    'programming': [
        'stackoverflow.com',
        'docs.python.org',
        'developer.mozilla.org',
        'react.dev',
        'reactjs.org',
        'vuejs.org',
        'angular.io',
        'nodejs.org',
        'npmjs.com',
        'github.com',
        'gitlab.com',
        'bitbucket.org',
        'digitalocean.com',
        'heroku.com',
        'vercel.com',
        'netlify.com',
    ],
    'cloud': [
        'aws.amazon.com',
        'docs.aws.amazon.com',
        'cloud.google.com',
        'docs.microsoft.com',
        'azure.microsoft.com',
    ],
    'databases': [
        'postgresql.org',
        'mongodb.com',
        'redis.io',
        'mysql.com',
    ],
    'government': [
        '.gov',
    ],
    'education': [
        '.edu',
    ],
}


def matches_domain(domain: str, target_domains: list) -> bool:
    """Check if domain matches any target domain pattern."""
    domain_lower = domain.lower()
    for target in target_domains:
        target_lower = target.lower()
        if domain_lower == target_lower:
            return True
        if domain_lower.endswith('.' + target_lower):
            return True
        if target_lower.startswith('.') and domain_lower.endswith(target_lower):
            return True
    return False


def document_generator(files, file_type: str, target_domains: list, limit: int):
    """
    Generator that yields documents from files, with domain filtering.

    Args:
        files: List of file paths
        file_type: 'warc' or 'wet'
        target_domains: List of target domains
        limit: Maximum number of documents to yield

    Yields:
        Document dictionaries
    """
    parser = WARCParser(min_content_length=200) if file_type == "warc" else WETParser(min_content_length=200)
    count = 0

    for file_path in files:
        logger.info(f"Processing: {file_path.name}")

        for doc in parser.parse(str(file_path)):
            if count >= limit:
                return

            # Domain filtering (early stage)
            if not matches_domain(doc.domain, target_domains):
                continue

            yield {
                'url': doc.url,
                'title': doc.title or "Untitled",
                'content': doc.content,
                'domain': doc.domain,
                'crawl_date': int(time.time()),
                'source_file': str(file_path)
            }
            count += 1


def main():
    parser = argparse.ArgumentParser(
        description="Production ingestion with checkpointing, filtering, and embeddings",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
    %(prog)s --category programming --limit 5000
    %(prog)s --domains "stackoverflow.com,github.com" --limit 1000 --embeddings
    %(prog)s --category education --limit 10000 --embeddings --job-id edu-ingest
    %(prog)s --category programming --resume --job-id edu-ingest
        """
    )

    # Source configuration
    parser.add_argument(
        "--crawl",
        default="CC-MAIN-2024-10",
        help="Common Crawl ID (default: CC-MAIN-2024-10)"
    )
    parser.add_argument(
        "--segments",
        type=int,
        default=50,
        help="Number of segments to process (default: 50)"
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=5000,
        help="Maximum documents to index (default: 5000)"
    )
    parser.add_argument(
        "--domains",
        help="Comma-separated list of domains (e.g., stackoverflow.com,github.com)"
    )
    parser.add_argument(
        "--category",
        choices=list(QUALITY_DOMAINS.keys()),
        help="Pre-defined category of domains"
    )

    # File type
    parser.add_argument(
        "--file-type",
        choices=["wet", "warc"],
        default="warc",
        help="File type (default: warc for better content)"
    )

    # Output and connection
    parser.add_argument(
        "--output",
        default="data/raw",
        help="Output directory for downloaded files"
    )
    parser.add_argument(
        "--vespa-url",
        default="http://localhost:19080",
        help="Vespa URL (default: http://localhost:19080)"
    )

    # Control flow
    parser.add_argument(
        "--skip-download",
        action="store_true",
        help="Use existing downloaded files"
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        help="Resume from checkpoint if available"
    )
    parser.add_argument(
        "--job-id",
        help="Job ID for checkpointing (auto-generated if not provided)"
    )

    # Features
    parser.add_argument(
        "--embeddings",
        action="store_true",
        help="Generate embeddings for semantic search"
    )
    parser.add_argument(
        "--embedding-model",
        default="all-MiniLM-L6-v2",
        help="Embedding model (default: all-MiniLM-L6-v2)"
    )
    parser.add_argument(
        "--config",
        default="config/curation.yaml",
        help="Curation config file (default: config/curation.yaml)"
    )

    # Logging
    parser.add_argument(
        "--log-level",
        default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        help="Log level (default: INFO)"
    )

    args = parser.parse_args()

    # Setup logging
    setup_logging(log_level=args.log_level)

    # Determine target domains
    if args.domains:
        target_domains = [d.strip() for d in args.domains.split(',')]
    elif args.category:
        target_domains = QUALITY_DOMAINS[args.category]
        logger.info(f"Using {args.category} domains: {target_domains}")
    else:
        target_domains = QUALITY_DOMAINS['programming'] + ['.edu']
        logger.info("Using default domains: programming + .edu")

    logger.info(f"Target domains: {target_domains}")
    logger.info(f"File type: {args.file_type}")
    logger.info(f"Limit: {args.limit}")
    logger.info(f"Embeddings: {args.embeddings}")

    # Generate job ID if not provided
    job_id = args.job_id or f"ingest_{args.category or 'custom'}_{uuid4().hex[:8]}"
    logger.info(f"Job ID: {job_id}")

    # Initialize Vespa client
    vespa_client = VespaClient(args.vespa_url)
    if not vespa_client.health_check():
        logger.error("Cannot connect to Vespa")
        sys.exit(1)
    logger.info("Connected to Vespa")

    # Download files
    if not args.skip_download:
        logger.info(f"\nDownloading {args.segments} {args.file_type} segments...")
        downloader = CommonCrawlDownloader(output_dir=args.output)
        segments = downloader.list_segments(args.crawl, args.file_type, limit=args.segments)
        downloaded_files = downloader.download_segments(segments)
    else:
        if args.file_type == "warc":
            downloaded_files = list(Path(args.output).rglob("*.warc.gz"))
        else:
            downloaded_files = list(Path(args.output).rglob("*.wet.gz"))
        logger.info(f"Using {len(downloaded_files)} existing files")

    if not downloaded_files:
        logger.error("No files to process")
        sys.exit(1)

    # Create ingestion pipeline
    pipeline = create_pipeline_from_config(
        vespa_client=vespa_client,
        config_path=args.config,
        generate_embeddings=args.embeddings,
        embedding_model=args.embedding_model
    )

    # Override domain filter with CLI targets
    if target_domains:
        domain_config = DomainFilterConfig(
            whitelist=target_domains,
            blacklist=[],
            allow_subdomains=True,
            case_sensitive=False
        )
        pipeline.domain_filter = DomainFilter(domain_config)

    # Check for checkpoint
    checkpoint = None
    if args.resume:
        checkpoint = pipeline.checkpoint_manager.load_checkpoint(job_id)
        if checkpoint:
            logger.info(f"Found checkpoint: {checkpoint['indexed_count']} documents already indexed")
        else:
            logger.info("No checkpoint found, starting fresh")

    # Process and index
    logger.info("\nStarting ingestion...")
    start_time = time.time()

    # Create document generator
    doc_gen = document_generator(
        files=downloaded_files,
        file_type=args.file_type,
        target_domains=target_domains,
        limit=args.limit
    )

    # Run pipeline
    stats = pipeline.process_and_index(
        documents=doc_gen,
        job_id=job_id,
        resume_from_checkpoint=args.resume
    )

    elapsed = time.time() - start_time

    # Print summary
    logger.info(f"\n{'='*60}")
    logger.info("INGESTION SUMMARY")
    logger.info(f"{'='*60}")
    logger.info(f"Job ID: {job_id}")
    logger.info(f"Documents processed: {stats['processed']}")
    logger.info(f"Documents indexed: {stats['indexed']}")
    logger.info(f"Filtered by domain: {stats['filtered_domain']}")
    logger.info(f"Filtered by content: {stats['filtered_content']}")
    logger.info(f"Filtered by validation: {stats['filtered_validation']}")
    logger.info(f"PII masked: {stats['pii_masked']}")
    logger.info(f"Embedding errors: {stats['embedding_errors']}")
    logger.info(f"Index errors: {stats['index_errors']}")
    logger.info(f"Time: {elapsed:.1f}s")
    logger.info(f"Throughput: {stats['indexed'] / elapsed:.1f} docs/sec" if elapsed > 0 else "N/A")

    # Clean up checkpoint on success
    if stats['indexed'] >= args.limit:
        pipeline.checkpoint_manager.delete_checkpoint(job_id)
        logger.info("Checkpoint cleaned up (ingestion complete)")

    logger.info(f"\nSearch at: http://localhost:8080")


if __name__ == "__main__":
    main()

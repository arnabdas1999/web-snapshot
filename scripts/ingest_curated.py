#!/usr/bin/env python
"""
Download and index specific high-quality domains from Common Crawl.

This approach filters by domain during parsing, giving you curated content
for regulated entities.

Usage:
    python scripts/ingest_curated.py --domains docs.python.org,stackoverflow.com --limit 1000
"""

import argparse
import logging
import time
import sys
import re
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from src.ingestion.download import CommonCrawlDownloader
from src.ingestion.parser import WETParser, WARCParser
from src.search.vespa_client import VespaClient

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger(__name__)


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
        # Exact match
        if domain_lower == target_lower:
            return True
        # Subdomain match (e.g., docs.python.org matches python.org)
        if domain_lower.endswith('.' + target_lower):
            return True
        # Wildcard match (e.g., .gov matches all .gov domains)
        if target_lower.startswith('.') and domain_lower.endswith(target_lower):
            return True
    return False


def main():
    parser = argparse.ArgumentParser(description="Ingest curated domains from Common Crawl")
    parser.add_argument(
        "--crawl",
        default="CC-MAIN-2024-10",
        help="Common Crawl ID"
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
        help="Maximum documents to index"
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
    parser.add_argument(
        "--output",
        default="data/raw",
        help="Output directory"
    )
    parser.add_argument(
        "--vespa-url",
        default="http://localhost:19080",
        help="Vespa URL"
    )
    parser.add_argument(
        "--skip-download",
        action="store_true",
        help="Use existing downloaded files"
    )
    parser.add_argument(
        "--file-type",
        choices=["wet", "warc"],
        default="warc",
        help="File type to download (default: warc for better content quality)"
    )

    args = parser.parse_args()

    # Determine target domains
    if args.domains:
        target_domains = [d.strip() for d in args.domains.split(',')]
    elif args.category:
        target_domains = QUALITY_DOMAINS[args.category]
        logger.info(f"Using {args.category} domains: {target_domains}")
    else:
        # Default: programming + education
        target_domains = QUALITY_DOMAINS['programming'] + ['.edu']
        logger.info("Using default domains: programming + .edu")

    logger.info(f"Target domains: {target_domains}")

    # Initialize
    if not args.skip_download:
        downloader = CommonCrawlDownloader(output_dir=args.output)
    vespa_client = VespaClient(args.vespa_url)

    # Check Vespa
    if not vespa_client.health_check():
        logger.error("Cannot connect to Vespa")
        sys.exit(1)

    # Download
    if not args.skip_download:
        logger.info(f"\nDownloading {args.segments} {args.file_type} segments...")
        segments = downloader.list_segments(args.crawl, args.file_type, limit=args.segments)
        downloaded_files = downloader.download_segments(segments)
    else:
        if args.file_type == "warc":
            downloaded_files = list(Path(args.output).rglob("*.warc.gz"))
        else:
            downloaded_files = list(Path(args.output).rglob("*.wet.gz"))

    # Parse and index
    logger.info(f"\nProcessing {len(downloaded_files)} files...")
    logger.info(f"Looking for domains matching: {target_domains}")
    logger.info(f"File type: {args.file_type}")

    if args.file_type == "warc":
        doc_parser = WARCParser(min_content_length=200)
    else:
        doc_parser = WETParser(min_content_length=200)
    total_indexed = 0
    total_seen = 0
    total_matched = 0
    start_time = time.time()

    for file_path in downloaded_files:
        logger.info(f"\nProcessing: {file_path.name}")

        for doc in doc_parser.parse(str(file_path)):
            total_seen += 1

            # Check if domain matches
            if not matches_domain(doc.domain, target_domains):
                continue

            total_matched += 1

            # Index document
            doc_data = {
                'url': doc.url,
                'title': doc.title or "Untitled",
                'content': doc.content,
                'domain': doc.domain,
                'crawl_date': int(time.time()),
                'content_length': len(doc.content)
            }

            if vespa_client.index_document(doc_data):
                total_indexed += 1
                if total_indexed % 50 == 0:
                    logger.info(f"Indexed {total_indexed} documents (matched {total_matched} from {total_seen} seen)")

            if total_indexed >= args.limit:
                break

        if total_indexed >= args.limit:
            break

    elapsed = time.time() - start_time
    logger.info(f"\n{'='*60}")
    logger.info("SUMMARY")
    logger.info(f"{'='*60}")
    logger.info(f"Documents seen: {total_seen}")
    logger.info(f"Documents matching domains: {total_matched}")
    logger.info(f"Documents indexed: {total_indexed}")
    logger.info(f"Match rate: {total_matched/total_seen*100:.2f}%" if total_seen > 0 else "N/A")
    logger.info(f"Time: {elapsed:.1f}s")
    logger.info(f"\nSearch at: http://localhost:8080")


if __name__ == "__main__":
    main()

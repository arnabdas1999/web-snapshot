#!/usr/bin/env python
"""
End-to-end pipeline: Download Common Crawl data and index into Vespa.

Usage:
    python scripts/ingest_real_data.py --segments 1 --limit 1000
"""

import argparse
import logging
import time
import sys
import re
from pathlib import Path

# Add project root to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from src.ingestion.download import CommonCrawlDownloader
from src.ingestion.parser import WETParser, WARCParser
from src.search.vespa_client import VespaClient

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger(__name__)


# Quality filters
SKIP_DOMAINS = {
    # Adult content
    'porn', 'xxx', 'sex', 'adult', 'cam', 'nude',
    # Spam/low quality
    'bet', 'casino', 'gambl', 'poker', 'slot',
    # Ad-heavy sites
    'click', 'ads', 'sponsor',
}

SKIP_CONTENT_PATTERNS = [
    r'18\s*\+',
    r'adult\s*content',
    r'nsfw',
    r'porn',
    r'xxx',
]


def is_quality_content(doc) -> bool:
    """Check if document meets quality standards."""
    domain = doc.domain.lower()

    # Skip blacklisted domains
    for skip in SKIP_DOMAINS:
        if skip in domain:
            return False

    # Check content for spam patterns
    content_lower = doc.content.lower()
    for pattern in SKIP_CONTENT_PATTERNS:
        if re.search(pattern, content_lower, re.IGNORECASE):
            return False

    # Skip very short content
    if len(doc.content) < 200:
        return False

    # Skip content with too many non-alpha characters
    alpha_count = sum(c.isalpha() or c.isspace() for c in doc.content)
    if alpha_count / len(doc.content) < 0.6:
        return False

    # Skip if title is empty or looks like garbage
    if not doc.title or doc.title == 'Untitled':
        # Only skip if URL also looks like garbage
        if len(domain) < 5 or domain.replace('.', '').isdigit():
            return False

    return True


def main():
    parser = argparse.ArgumentParser(description="Ingest Common Crawl data into Vespa")
    parser.add_argument(
        "--crawl",
        default="CC-MAIN-2024-10",
        help="Common Crawl ID (default: CC-MAIN-2024-10)"
    )
    parser.add_argument(
        "--segments",
        type=int,
        default=1,
        help="Number of segments to download (default: 1)"
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=1000,
        help="Maximum documents to index (default: 1000)"
    )
    parser.add_argument(
        "--output",
        default="data/raw",
        help="Output directory for raw data"
    )
    parser.add_argument(
        "--vespa-url",
        default="http://localhost:19080",
        help="Vespa URL"
    )
    parser.add_argument(
        "--min-content",
        type=int,
        default=200,
        help="Minimum content length in characters (default: 200)"
    )
    parser.add_argument(
        "--skip-download",
        action="store_true",
        help="Skip download, use existing files"
    )
    parser.add_argument(
        "--file-type",
        choices=["wet", "warc"],
        default="warc",
        help="File type to download (default: warc for better content quality)"
    )

    args = parser.parse_args()

    # Initialize
    if not args.skip_download:
        downloader = CommonCrawlDownloader(output_dir=args.output)
    vespa_client = VespaClient(args.vespa_url)

    # Check Vespa connection
    logger.info("Checking Vespa connection...")
    if not vespa_client.health_check():
        logger.error("Cannot connect to Vespa. Make sure it's running.")
        sys.exit(1)
    logger.info("Vespa is connected")

    # Step 1: Download segments
    if not args.skip_download:
        logger.info(f"\n{'='*60}")
        logger.info("STEP 1: Downloading Common Crawl data")
        logger.info(f"{'='*60}")
        logger.info(f"Crawl: {args.crawl}")
        logger.info(f"Segments: {args.segments}")
        logger.info(f"File type: {args.file_type}")

        segments = downloader.list_segments(args.crawl, args.file_type, limit=args.segments)
        logger.info(f"Found {len(segments)} segments to download")

        downloaded_files = downloader.download_segments(segments)

        if not downloaded_files:
            logger.error("No files downloaded")
            sys.exit(1)
    else:
        # Find existing files
        if args.file_type == "warc":
            downloaded_files = list(Path(args.output).rglob("*.warc.gz"))
        else:
            downloaded_files = list(Path(args.output).rglob("*.wet.gz"))
        logger.info(f"Using {len(downloaded_files)} existing files")

    # Step 2: Parse and index
    logger.info(f"\n{'='*60}")
    logger.info("STEP 2: Parsing and indexing documents")
    logger.info(f"{'='*60}")
    logger.info(f"Max documents: {args.limit}")
    logger.info(f"Min content length: {args.min_content} chars")
    logger.info(f"File type: {args.file_type}")

    total_indexed = 0
    total_skipped = 0
    total_filtered = 0
    if args.file_type == "warc":
        doc_parser = WARCParser(min_content_length=args.min_content)
    else:
        doc_parser = WETParser(min_content_length=args.min_content)

    start_time = time.time()

    for file_path in downloaded_files:
        logger.info(f"\nProcessing: {file_path}")

        for doc in doc_parser.parse(str(file_path)):
            # Quality filter
            if not is_quality_content(doc):
                total_filtered += 1
                continue

            # Prepare document
            doc_data = {
                'url': doc.url,
                'title': doc.title or doc.url.split('/')[-1] or "Untitled",
                'content': doc.content,
                'domain': doc.domain,
                'crawl_date': int(time.time()),
                'content_length': len(doc.content)
            }

            # Index
            if vespa_client.index_document(doc_data):
                total_indexed += 1
                if total_indexed % 100 == 0:
                    elapsed = time.time() - start_time
                    rate = total_indexed / elapsed if elapsed > 0 else 0
                    logger.info(f"Indexed {total_indexed} documents ({rate:.1f} docs/sec)")
            else:
                total_skipped += 1

            # Stop at limit
            if total_indexed >= args.limit:
                break

        if total_indexed >= args.limit:
            break

    # Summary
    elapsed = time.time() - start_time
    logger.info(f"\n{'='*60}")
    logger.info("SUMMARY")
    logger.info(f"{'='*60}")
    logger.info(f"Total indexed: {total_indexed}")
    logger.info(f"Total skipped (indexing failed): {total_skipped}")
    logger.info(f"Total filtered (quality check): {total_filtered}")
    logger.info(f"Time elapsed: {elapsed:.1f} seconds")
    logger.info(f"Indexing rate: {total_indexed/elapsed:.1f} docs/sec")
    logger.info(f"\nSearch your data at: http://localhost:8080")


if __name__ == "__main__":
    main()

"""
Common Crawl Download Module

Downloads WET/WARC files from Common Crawl's public S3 bucket.
Supports segment listing, filtering, and batch downloading.
"""

import os
import gzip
import json
import logging
import requests
from pathlib import Path
from typing import Optional
from dataclasses import dataclass
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor, as_completed

import boto3
from botocore import UNSIGNED
from botocore.config import Config
from tqdm import tqdm

logger = logging.getLogger(__name__)


@dataclass
class CrawlSegment:
    """Represents a Common Crawl segment."""
    crawl_id: str
    segment_id: str
    file_type: str  # 'warc', 'wet', or 'wat'
    url: str
    size_bytes: int
    filename: str


class CommonCrawlDownloader:
    """
    Downloads data from Common Crawl.

    Common Crawl provides monthly crawls with billions of web pages.
    Data is stored in AWS S3 and accessible without authentication.

    Usage:
        downloader = CommonCrawlDownloader(output_dir="data/raw")
        segments = downloader.list_segments("CC-MAIN-2024-10", "wet")
        downloader.download_segments(segments[:10])
    """

    BASE_URL = "https://data.commoncrawl.org"
    S3_BUCKET = "commoncrawl"

    # Available crawl indices
    CRAWL_INDEX_URL = "https://index.commoncrawl.org/collinfo.json"

    def __init__(
        self,
        output_dir: str = "data/raw",
        max_workers: int = 4,
        use_s3: bool = False
    ):
        """
        Initialize the downloader.

        Args:
            output_dir: Directory to store downloaded files
            max_workers: Number of parallel download threads
            use_s3: If True, use boto3 with unsigned requests for S3 access
        """
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.max_workers = max_workers
        self.use_s3 = use_s3

        if use_s3:
            self.s3_client = boto3.client(
                's3',
                config=Config(signature_version=UNSIGNED)
            )
        else:
            self.s3_client = None

    def list_available_crawls(self) -> list[dict]:
        """
        List all available Common Crawl indices.

        Returns:
            List of crawl info dicts with id, name, and time gateway
        """
        response = requests.get(self.CRAWL_INDEX_URL, timeout=30)
        response.raise_for_status()
        crawls = response.json()

        return [
            {
                "id": c["id"],
                "name": c["name"],
                "time_gateway": c.get("timegate", "")
            }
            for c in crawls
        ]

    def list_segments(
        self,
        crawl_id: str,
        file_type: str = "wet",
        limit: Optional[int] = None
    ) -> list[CrawlSegment]:
        """
        List all segment files for a given crawl.

        Args:
            crawl_id: Crawl identifier (e.g., "CC-MAIN-2024-10")
            file_type: Type of file ('warc', 'wet', or 'wat')
            limit: Maximum number of segments to return

        Returns:
            List of CrawlSegment objects
        """
        file_type = file_type.lower()
        if file_type not in ("warc", "wet", "wat"):
            raise ValueError(f"Invalid file_type: {file_type}. Must be 'warc', 'wet', or 'wat'")

        # Get the crawl paths file
        paths_url = f"{self.BASE_URL}/crawl-data/{crawl_id}/{file_type}.paths.gz"
        logger.info(f"Fetching segment paths from {paths_url}")

        response = requests.get(paths_url, timeout=60)
        response.raise_for_status()

        # Decompress and parse paths
        paths_data = gzip.decompress(response.content).decode('utf-8')
        paths = [p.strip() for p in paths_data.strip().split('\n') if p.strip()]

        segments = []
        for path in paths[:limit] if limit else paths:
            filename = os.path.basename(path)
            url = f"{self.BASE_URL}/{path}"

            # Estimate size (approximate based on typical file sizes)
            size_estimate = {
                'wet': 500 * 1024 * 1024,  # ~500MB compressed
                'warc': 1024 * 1024 * 1024,  # ~1GB compressed
                'wat': 300 * 1024 * 1024,   # ~300MB compressed
            }.get(file_type, 500 * 1024 * 1024)

            segment = CrawlSegment(
                crawl_id=crawl_id,
                segment_id=filename.replace(f'.{file_type}.gz', ''),
                file_type=file_type,
                url=url,
                size_bytes=size_estimate,
                filename=filename
            )
            segments.append(segment)

        logger.info(f"Found {len(segments)} {file_type} segments for {crawl_id}")
        return segments

    def download_segment(
        self,
        segment: CrawlSegment,
        overwrite: bool = False
    ) -> Path:
        """
        Download a single segment file.

        Args:
            segment: CrawlSegment to download
            overwrite: If True, overwrite existing files

        Returns:
            Path to downloaded file
        """
        crawl_dir = self.output_dir / segment.crawl_id / segment.file_type
        crawl_dir.mkdir(parents=True, exist_ok=True)
        output_path = crawl_dir / segment.filename

        if output_path.exists() and not overwrite:
            logger.debug(f"File already exists: {output_path}")
            return output_path

        logger.info(f"Downloading {segment.filename}...")

        if self.use_s3:
            s3_key = f"crawl-data/{segment.crawl_id}/{segment.file_type}/{segment.filename}"
            self.s3_client.download_file(
                self.S3_BUCKET,
                s3_key,
                str(output_path)
            )
        else:
            response = requests.get(segment.url, stream=True, timeout=300)
            response.raise_for_status()

            total_size = int(response.headers.get('content-length', 0))

            with open(output_path, 'wb') as f:
                with tqdm(
                    total=total_size,
                    unit='B',
                    unit_scale=True,
                    desc=segment.filename
                ) as pbar:
                    for chunk in response.iter_content(chunk_size=8192):
                        f.write(chunk)
                        pbar.update(len(chunk))

        logger.info(f"Downloaded to {output_path}")
        return output_path

    def download_segments(
        self,
        segments: list[CrawlSegment],
        overwrite: bool = False
    ) -> list[Path]:
        """
        Download multiple segment files in parallel.

        Args:
            segments: List of CrawlSegments to download
            overwrite: If True, overwrite existing files

        Returns:
            List of paths to downloaded files
        """
        paths = []

        with ThreadPoolExecutor(max_workers=self.max_workers) as executor:
            futures = {
                executor.submit(self.download_segment, seg, overwrite): seg
                for seg in segments
            }

            for future in tqdm(
                as_completed(futures),
                total=len(futures),
                desc="Downloading segments"
            ):
                try:
                    path = future.result()
                    paths.append(path)
                except Exception as e:
                    logger.error(f"Failed to download {futures[future].filename}: {e}")

        return paths

    def get_crawl_stats(self, crawl_id: str) -> dict:
        """
        Get statistics about a crawl.

        Args:
            crawl_id: Crawl identifier

        Returns:
            Dict with crawl statistics
        """
        wet_segments = self.list_segments(crawl_id, "wet", limit=1)

        return {
            "crawl_id": crawl_id,
            "wet_files_count": len(self.list_segments(crawl_id, "wet")),
            "warc_files_count": len(self.list_segments(crawl_id, "warc")),
            "wat_files_count": len(self.list_segments(crawl_id, "wat")),
            "estimated_size_gb": sum(
                s.size_bytes for s in self.list_segments(crawl_id, "wet")
            ) / (1024**3)
        }


def main():
    """CLI entry point for downloading Common Crawl data."""
    import argparse

    parser = argparse.ArgumentParser(description="Download Common Crawl data")
    parser.add_argument(
        "--crawl",
        required=True,
        help="Crawl ID (e.g., CC-MAIN-2024-10)"
    )
    parser.add_argument(
        "--type",
        choices=["wet", "warc", "wat"],
        default="wet",
        help="File type to download (default: wet)"
    )
    parser.add_argument(
        "--segments",
        type=int,
        default=None,
        help="Number of segments to download (default: all)"
    )
    parser.add_argument(
        "--output",
        default="data/raw",
        help="Output directory (default: data/raw)"
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=4,
        help="Number of parallel downloads (default: 4)"
    )
    parser.add_argument(
        "--list-crawls",
        action="store_true",
        help="List available crawls and exit"
    )
    parser.add_argument(
        "--stats",
        action="store_true",
        help="Show crawl statistics and exit"
    )

    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(levelname)s - %(message)s"
    )

    downloader = CommonCrawlDownloader(
        output_dir=args.output,
        max_workers=args.workers
    )

    if args.list_crawls:
        crawls = downloader.list_available_crawls()
        print("\nAvailable Crawls:")
        print("-" * 60)
        for crawl in crawls[:20]:  # Show latest 20
            print(f"  {crawl['id']}: {crawl['name']}")
        print(f"\n  ... and {len(crawls) - 20} more")
        return

    if args.stats:
        stats = downloader.get_crawl_stats(args.crawl)
        print(f"\nCrawl Statistics for {args.crawl}:")
        print("-" * 60)
        for key, value in stats.items():
            print(f"  {key}: {value}")
        return

    # Download segments
    segments = downloader.list_segments(args.crawl, args.type, limit=args.segments)

    print(f"\nDownloading {len(segments)} {args.type} segments from {args.crawl}")
    print(f"Output directory: {args.output}")
    print("-" * 60)

    paths = downloader.download_segments(segments)

    print(f"\nDownloaded {len(paths)} files to {args.output}")


if __name__ == "__main__":
    main()

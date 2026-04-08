"""Ingestion module for downloading and parsing Common Crawl data."""

from .download import CommonCrawlDownloader, CrawlSegment
from .parser import WETParser, WARCParser, BatchParser, WebDocument

__all__ = [
    'CommonCrawlDownloader',
    'CrawlSegment',
    'WETParser',
    'WARCParser',
    'BatchParser',
    'WebDocument',
]

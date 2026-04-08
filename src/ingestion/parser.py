"""
WARC/WET File Parser

Parses Common Crawl WET and WARC files to extract web page content.
"""

import gzip
import logging
import re
from pathlib import Path
from typing import Iterator, Optional
from dataclasses import dataclass
from urllib.parse import urlparse

from warcio import ArchiveIterator
from warcio.statusandheaders import StatusAndHeaders
from bs4 import BeautifulSoup
import trafilatura

logger = logging.getLogger(__name__)


# WARC header names to skip when extracting content
WARC_HEADERS = {
    'warc/1.0', 'warc/1.1',
    'warc-type', 'warc-target-uri', 'warc-date', 'warc-record-id',
    'warc-block-digest', 'warc-payload-digest', 'warc-ip-address',
    'warc-identified-content-language', 'warc-refers-to',
    'content-type', 'content-length',
}


@dataclass
class WebDocument:
    """Represents a parsed web document."""
    url: str
    title: str
    content: str
    html: Optional[str]
    domain: str
    crawl_date: str
    content_type: str
    language: Optional[str] = None
    metadata: dict = None

    def __post_init__(self):
        if self.metadata is None:
            self.metadata = {}

    def to_dict(self) -> dict:
        """Convert to dictionary for indexing."""
        return {
            "url": self.url,
            "title": self.title,
            "content": self.content,
            "domain": self.domain,
            "crawl_date": self.crawl_date,
            "content_type": self.content_type,
            "language": self.language,
            "metadata": self.metadata
        }


class WETParser:
    """
    Parser for WET (WARC Encapsulated Text) files.

    WET files contain extracted plain text from web pages.
    They are smaller and faster to process than WARC files.

    Usage:
        parser = WETParser()
        for doc in parser.parse("data/CC-MAIN-2024-10.wet.gz"):
            print(doc.url, doc.title)
    """

    def __init__(
        self,
        min_content_length: int = 200,
        max_content_length: int = 100000
    ):
        """
        Initialize the WET parser.

        Args:
            min_content_length: Minimum content length to include
            max_content_length: Maximum content length to include
        """
        self.min_content_length = min_content_length
        self.max_content_length = max_content_length

    def parse(self, file_path: str) -> Iterator[WebDocument]:
        """
        Parse a WET file and yield WebDocuments.

        Args:
            file_path: Path to WET file (can be gzipped)

        Yields:
            WebDocument objects
        """
        path = Path(file_path)

        if path.suffix == '.gz':
            open_func = gzip.open
            mode = 'rt'
        else:
            open_func = open
            mode = 'r'

        with open_func(path, mode, encoding='utf-8', errors='replace') as f:
            current_url = None
            current_content = []
            current_metadata = {}
            in_content = False  # Track if we're past headers

            for line in f:
                line = line.rstrip('\n\r')

                # WARC record start
                if line.lower().startswith('warc/'):
                    # Yield previous document if exists
                    if current_url and current_content:
                        content = self._clean_content('\n'.join(current_content))
                        if self._is_valid_content(content):
                            yield WebDocument(
                                url=current_url,
                                title=self._extract_title(current_metadata, current_url, current_content),
                                content=content,
                                html=None,
                                domain=self._extract_domain(current_url),
                                crawl_date=current_metadata.get('WARC-Date', ''),
                                content_type='text/plain',
                                metadata={}
                            )

                    # Reset for new document
                    current_url = None
                    current_content = []
                    current_metadata = {}
                    in_content = False
                    continue

                # Empty line marks end of headers
                if line == '' and current_url is not None and not in_content:
                    in_content = True
                    continue

                # Parse headers
                if not in_content:
                    line_lower = line.lower()
                    if line_lower.startswith('warc-target-uri:'):
                        current_url = line.split(':', 1)[1].strip()
                    elif ':' in line:
                        parts = line.split(':', 1)
                        if len(parts) == 2:
                            key = parts[0].strip()
                            value = parts[1].strip()
                            current_metadata[key] = value
                else:
                    # Content line - skip if it looks like a WARC header
                    if not self._is_warc_header_line(line):
                        current_content.append(line)

            # Yield last document
            if current_url and current_content:
                content = self._clean_content('\n'.join(current_content))
                if self._is_valid_content(content):
                    yield WebDocument(
                        url=current_url,
                        title=self._extract_title(current_metadata, current_url, current_content),
                        content=content,
                        html=None,
                        domain=self._extract_domain(current_url),
                        crawl_date=current_metadata.get('WARC-Date', ''),
                        content_type='text/plain',
                        metadata={}
                    )

    def _is_warc_header_line(self, line: str) -> bool:
        """Check if a line looks like a WARC header."""
        line_lower = line.lower()
        for header in WARC_HEADERS:
            if line_lower.startswith(header):
                return True
        # Also skip lines that look like UUIDs or digests
        if re.match(r'^[a-f0-9-]{30,}', line_lower):
            return True
        if re.match(r'^sha1:', line_lower):
            return True
        return False

    def _clean_content(self, content: str) -> str:
        """Clean and normalize content."""
        # Remove any remaining WARC header lines
        lines = content.split('\n')
        cleaned_lines = []
        for line in lines:
            line = line.strip()
            if not self._is_warc_header_line(line):
                cleaned_lines.append(line)

        content = ' '.join(cleaned_lines)

        # Normalize whitespace
        content = re.sub(r'\s+', ' ', content)

        # Remove common boilerplate patterns
        content = re.sub(r'Copyright © \d{4}.*?(?=\s|$)', '', content, flags=re.IGNORECASE)

        return content.strip()

    def _is_valid_content(self, content: str) -> bool:
        """Check if content is valid for indexing."""
        if len(content) < self.min_content_length:
            return False
        if len(content) > self.max_content_length:
            return False

        # Skip content that's mostly non-text
        alpha_ratio = sum(c.isalpha() or c.isspace() for c in content) / max(len(content), 1)
        if alpha_ratio < 0.5:
            return False

        return True

    def _extract_title(self, metadata: dict, url: str, content) -> str:
        """Extract title from content, metadata, or URL.

        Args:
            metadata: WARC metadata dict
            url: Document URL
            content: Either a string or list of content lines
        """
        # Handle both string and list content
        if isinstance(content, str):
            lines = content.split('\n')
        else:
            lines = content

        # Try to get title from first meaningful line of content
        for line in lines[:10]:  # Check first 10 lines
            line = line.strip()
            # Skip empty lines, very short lines, and navigation/UI text
            if len(line) > 15 and len(line) < 200:
                # Skip common non-title patterns
                skip_patterns = ['skip to', 'navigation', 'menu', 'search', 'sign in',
                                'log in', 'home', 'back to', 'loading', 'toggle',
                                'documentation', 'github', 'stackoverflow', 'npm search',
                                'theme auto', 'dark mode', 'table of contents']
                if not any(p in line.lower() for p in skip_patterns):
                    # Clean up the title - take first meaningful part
                    title = line.split('—')[0].split('|')[0].split('·')[0].strip()
                    # Remove common suffixes
                    for suffix in ['Documentation', 'Docs', 'npm', 'GitHub']:
                        if title.endswith(suffix) and len(title) > len(suffix) + 5:
                            title = title[:-len(suffix)].strip().rstrip('—|-·').strip()
                    if len(title) > 15:
                        return title[:150]

        # Try to get from URL path
        if url:
            try:
                parsed = urlparse(url)
                path = parsed.path.strip('/')
                if path and '/' not in path:
                    # Use filename as title
                    title = path.replace('-', ' ').replace('_', ' ').title()
                    if len(title) > 10:
                        return title[:100]
            except Exception:
                pass
        return 'Untitled'

    def _extract_domain(self, url: str) -> str:
        """Extract domain from URL."""
        try:
            parsed = urlparse(url)
            return parsed.netloc.lower()
        except Exception:
            return ''


class WARCParser:
    """
    Parser for WARC (Web ARChive) files.

    WARC files contain full HTTP responses including HTML.
    Use when you need more metadata than WET provides.

    Usage:
        parser = WARCParser()
        for doc in parser.parse("data/CC-MAIN-2024-10.warc.gz"):
            print(doc.url, doc.title)
    """

    def __init__(
        self,
        min_content_length: int = 200,
        max_content_length: int = 100000,
        extract_text: bool = True,
        use_trafilatura: bool = True
    ):
        """
        Initialize the WARC parser.

        Args:
            min_content_length: Minimum content length to include
            max_content_length: Maximum content length to include
            extract_text: If True, extract text from HTML
            use_trafilatura: If True, use trafilatura for text extraction
        """
        self.min_content_length = min_content_length
        self.max_content_length = max_content_length
        self.extract_text = extract_text
        self.use_trafilatura = use_trafilatura

    def parse(self, file_path: str) -> Iterator[WebDocument]:
        """
        Parse a WARC file and yield WebDocuments.

        Args:
            file_path: Path to WARC file

        Yields:
            WebDocument objects
        """
        path = Path(file_path)

        open_func = gzip.open if path.suffix == '.gz' else open

        with open_func(path, 'rb') as f:
            for record in ArchiveIterator(f):
                # Only process response records
                if record.rec_type != 'response':
                    continue

                # Get URL
                url = record.rec_headers.get_header('WARC-Target-URI')
                if not url:
                    continue

                # Get HTTP status
                http_headers = record.http_headers
                if not http_headers:
                    continue

                status_code = self._get_status_code(http_headers)
                if status_code != 200:
                    continue

                # Get content type
                content_type = http_headers.get_header('Content-Type', '')
                if 'text/html' not in content_type and 'text/plain' not in content_type:
                    continue

                # Get content
                html = record.content_stream().read().decode('utf-8', errors='replace')

                if not html or len(html) < self.min_content_length:
                    continue

                # Extract text if requested
                content = ''
                title = ''
                if self.extract_text:
                    content, title = self._extract_content(html, url)
                else:
                    content = html

                if len(content) < self.min_content_length:
                    continue
                if len(content) > self.max_content_length:
                    continue

                yield WebDocument(
                    url=url,
                    title=title,
                    content=content,
                    html=html if not self.extract_text else None,
                    domain=self._extract_domain(url),
                    crawl_date=record.rec_headers.get_header('WARC-Date', ''),
                    content_type=content_type,
                    metadata={
                        'record_id': record.rec_headers.get_header('WARC-Record-ID'),
                        'warc_type': record.rec_type,
                    }
                )

    def _get_status_code(self, headers: StatusAndHeaders) -> int:
        """Extract HTTP status code from headers."""
        try:
            status_line = headers.statusline
            match = re.search(r'(\d{3})', status_line)
            if match:
                return int(match.group(1))
        except Exception:
            pass
        return 0

    def _extract_content(self, html: str, url: str) -> tuple[str, str]:
        """
        Extract text content and title from HTML.

        Returns:
            Tuple of (content, title)
        """
        title = ''
        content = ''

        if self.use_trafilatura:
            # Use trafilatura for high-quality text extraction
            # favor_precision=True prioritizes main content, skipping nav/sidebar/footer
            content = trafilatura.extract(
                html,
                include_comments=False,
                include_tables=True,
                no_fallback=False,
                favor_precision=True,      # Prioritize main content only
                include_formatting=True,    # Preserve headings/lists as text structure
            ) or ''

            # Extract title with BeautifulSoup
            try:
                soup = BeautifulSoup(html, 'lxml')
                title_tag = soup.find('title')
                if title_tag:
                    title = title_tag.get_text().strip()[:200]
            except Exception:
                pass
        else:
            # Use BeautifulSoup for extraction
            try:
                soup = BeautifulSoup(html, 'lxml')

                # Remove script and style elements
                for element in soup(['script', 'style', 'nav', 'footer', 'header']):
                    element.decompose()

                # Get title
                title_tag = soup.find('title')
                if title_tag:
                    title = title_tag.get_text().strip()[:200]

                # Get text
                content = soup.get_text(separator=' ', strip=True)
            except Exception:
                content = html

        # Clean content
        content = re.sub(r'\s+', ' ', content).strip()

        return content, title

    def _extract_domain(self, url: str) -> str:
        """Extract domain from URL."""
        try:
            parsed = urlparse(url)
            return parsed.netloc.lower()
        except Exception:
            return ''


class BatchParser:
    """
    Parse multiple WET/WARC files in batch.

    Usage:
        parser = BatchParser(parser_type='wet')
        for doc in parser.parse_directory("data/raw/CC-MAIN-2024-10/wet/"):
            # Process document
            pass
    """

    def __init__(
        self,
        parser_type: str = 'wet',
        min_content_length: int = 200,
        batch_size: int = 1000
    ):
        """
        Initialize batch parser.

        Args:
            parser_type: 'wet' or 'warc'
            min_content_length: Minimum content length
            batch_size: Number of documents per batch
        """
        if parser_type == 'wet':
            self.parser = WETParser(min_content_length)
        elif parser_type == 'warc':
            self.parser = WARCParser(min_content_length)
        else:
            raise ValueError(f"Unknown parser type: {parser_type}")

        self.batch_size = batch_size

    def parse_file(self, file_path: str) -> Iterator[WebDocument]:
        """Parse a single file."""
        yield from self.parser.parse(file_path)

    def parse_directory(
        self,
        directory: str,
        pattern: str = "*.gz"
    ) -> Iterator[list[WebDocument]]:
        """
        Parse all files in a directory, yielding batches.

        Args:
            directory: Directory containing WET/WARC files
            pattern: Glob pattern for files

        Yields:
            Lists of WebDocument objects (batches)
        """
        dir_path = Path(directory)
        files = sorted(dir_path.glob(pattern))

        batch = []
        total_docs = 0

        for file_path in files:
            logger.info(f"Parsing {file_path.name}")

            for doc in self.parser.parse(str(file_path)):
                batch.append(doc)
                total_docs += 1

                if len(batch) >= self.batch_size:
                    yield batch
                    batch = []

        # Yield remaining documents
        if batch:
            yield batch

        logger.info(f"Parsed {total_docs} documents from {len(files)} files")


def main():
    """CLI entry point for parsing Common Crawl files."""
    import argparse
    import json

    parser = argparse.ArgumentParser(description="Parse Common Crawl files")
    parser.add_argument(
        "file",
        help="WET or WARC file to parse"
    )
    parser.add_argument(
        "--type",
        choices=["wet", "warc"],
        default=None,
        help="File type (auto-detected if not specified)"
    )
    parser.add_argument(
        "--output",
        help="Output JSONL file (default: stdout)"
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Maximum number of documents to parse"
    )
    parser.add_argument(
        "--stats",
        action="store_true",
        help="Show statistics only"
    )

    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(levelname)s - %(message)s"
    )

    # Auto-detect file type
    file_type = args.type
    if not file_type:
        if '.wet' in args.file.lower():
            file_type = 'wet'
        elif '.warc' in args.file.lower():
            file_type = 'warc'
        else:
            raise ValueError("Could not auto-detect file type. Please specify --type")

    # Create parser
    if file_type == 'wet':
        p = WETParser()
    else:
        p = WARCParser()

    # Parse
    count = 0
    domains = {}
    content_lengths = []

    output_file = None
    if args.output:
        output_file = open(args.output, 'w', encoding='utf-8')

    for doc in p.parse(args.file):
        count += 1

        if args.stats:
            domains[doc.domain] = domains.get(doc.domain, 0) + 1
            content_lengths.append(len(doc.content))
        elif output_file:
            output_file.write(json.dumps(doc.to_dict()) + '\n')
        else:
            print(json.dumps(doc.to_dict()))

        if args.limit and count >= args.limit:
            break

    if args.stats:
        print(f"\nStatistics for {args.file}")
        print("-" * 60)
        print(f"Total documents: {count}")
        print(f"Unique domains: {len(domains)}")
        if content_lengths:
            print(f"Avg content length: {sum(content_lengths) / len(content_lengths):.0f} chars")
        print(f"\nTop 10 domains:")
        for domain, cnt in sorted(domains.items(), key=lambda x: -x[1])[:10]:
            print(f"  {domain}: {cnt}")

    if output_file:
        output_file.close()
        print(f"Wrote {count} documents to {args.output}")


if __name__ == "__main__":
    main()

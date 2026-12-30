"""
Domain Filtering for Web Snapshot Curation

Provides whitelist/blacklist filtering for curated snapshots.
"""

import re
import fnmatch
import logging
from typing import Optional
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

import yaml

logger = logging.getLogger(__name__)


@dataclass
class FilterResult:
    """Result of domain filtering."""
    allowed: bool
    domain: str
    reason: str
    matched_rule: Optional[str] = None


@dataclass
class DomainFilterConfig:
    """Configuration for domain filtering."""
    whitelist: list[str] = field(default_factory=list)
    blacklist: list[str] = field(default_factory=list)
    allow_subdomains: bool = True
    case_sensitive: bool = False

    @classmethod
    def from_yaml(cls, path: str) -> 'DomainFilterConfig':
        """Load configuration from YAML file."""
        with open(path, 'r') as f:
            data = yaml.safe_load(f)

        return cls(
            whitelist=data.get('whitelist', []),
            blacklist=data.get('blacklist', []),
            allow_subdomains=data.get('allow_subdomains', True),
            case_sensitive=data.get('case_sensitive', False)
        )


class DomainFilter:
    """
    Filter documents based on domain whitelist/blacklist.

    Supports wildcard patterns and subdomain matching.

    Usage:
        config = DomainFilterConfig(
            whitelist=["*.gov", "stackoverflow.com"],
            blacklist=["*.facebook.com"]
        )
        filter = DomainFilter(config)

        result = filter.check("https://api.stackoverflow.com/questions")
        print(result.allowed)  # True
    """

    def __init__(self, config: Optional[DomainFilterConfig] = None):
        """
        Initialize domain filter.

        Args:
            config: Filter configuration (uses defaults if None)
        """
        self.config = config or DomainFilterConfig()
        self._compiled_whitelist = self._compile_patterns(self.config.whitelist)
        self._compiled_blacklist = self._compile_patterns(self.config.blacklist)

    def _compile_patterns(self, patterns: list[str]) -> list[re.Pattern]:
        """Compile wildcard patterns to regex."""
        compiled = []
        for pattern in patterns:
            # Convert wildcard to regex
            regex_pattern = fnmatch.translate(pattern)

            # Handle subdomain matching
            base_domain = pattern.removeprefix('*.')
            if self.config.allow_subdomains and not re.search(r'[*?\[]', base_domain):
                # Allow the base domain and all subdomains
                regex_pattern = rf'(^|.*\.){re.escape(base_domain)}$'

            flags = 0 if self.config.case_sensitive else re.IGNORECASE
            compiled.append(re.compile(regex_pattern, flags))

        return compiled

    def extract_domain(self, url: str) -> str:
        """Extract domain from URL."""
        try:
            parsed = urlparse(url)
            domain = parsed.netloc

            # Remove port if present
            if ':' in domain:
                domain = domain.split(':')[0]

            return domain.lower() if not self.config.case_sensitive else domain
        except Exception:
            return ''

    def _match_pattern(self, domain: str, patterns: list[re.Pattern]) -> Optional[str]:
        """Check if domain matches any pattern."""
        for i, pattern in enumerate(patterns):
            if pattern.match(domain):
                if self.config.allow_subdomains:
                    original_pattern = self.config.whitelist[i] if patterns == self._compiled_whitelist else self.config.blacklist[i]
                    return original_pattern
                return pattern.pattern
        return None

    def check(self, url: str) -> FilterResult:
        """
        Check if a URL is allowed based on domain rules.

        Args:
            url: URL to check

        Returns:
            FilterResult with allow/deny decision
        """
        domain = self.extract_domain(url)

        if not domain:
            return FilterResult(
                allowed=False,
                domain='',
                reason='Invalid URL or empty domain'
            )

        # Check blacklist first (deny takes precedence)
        if self.config.blacklist:
            matched = self._match_pattern(domain, self._compiled_blacklist)
            if matched:
                return FilterResult(
                    allowed=False,
                    domain=domain,
                    reason='Domain is blacklisted',
                    matched_rule=matched
                )

        # Check whitelist
        if self.config.whitelist:
            matched = self._match_pattern(domain, self._compiled_whitelist)
            if matched:
                return FilterResult(
                    allowed=True,
                    domain=domain,
                    reason='Domain is whitelisted',
                    matched_rule=matched
                )

            # Whitelist exists but domain not matched
            return FilterResult(
                allowed=False,
                domain=domain,
                reason='Domain not in whitelist'
            )

        # No whitelist, not blacklisted = allowed
        return FilterResult(
            allowed=True,
            domain=domain,
            reason='No restrictions apply'
        )

    def check_domain(self, domain: str) -> FilterResult:
        """Check if a domain is allowed."""
        # Create a pseudo-URL for checking
        return self.check(f"https://{domain}/")

    def filter_urls(self, urls: list[str]) -> tuple[list[str], list[str]]:
        """
        Filter a list of URLs.

        Args:
            urls: List of URLs to filter

        Returns:
            Tuple of (allowed_urls, blocked_urls)
        """
        allowed = []
        blocked = []

        for url in urls:
            result = self.check(url)
            if result.allowed:
                allowed.append(url)
            else:
                blocked.append(url)
                logger.debug(f"Blocked {url}: {result.reason}")

        return allowed, blocked

    def get_stats(self) -> dict:
        """Get filter statistics."""
        return {
            'whitelist_count': len(self.config.whitelist),
            'blacklist_count': len(self.config.blacklist),
            'allow_subdomains': self.config.allow_subdomains
        }


class ContentFilter:
    """
    Filter documents based on content rules.

    Can filter out:
    - Documents with specific keywords
    - Documents below quality threshold
    - Documents with specific content types
    """

    def __init__(
        self,
        blocked_keywords: Optional[list[str]] = None,
        min_content_length: int = 100,
        max_content_length: int = 10_000_000,
        blocked_content_types: Optional[list[str]] = None,
        require_title: bool = True
    ):
        """
        Initialize content filter.

        Args:
            blocked_keywords: Keywords that cause rejection
            min_content_length: Minimum content length
            max_content_length: Maximum content length
            blocked_content_types: Content types to block
            require_title: Require non-empty title
        """
        self.blocked_keywords = [kw.lower() for kw in (blocked_keywords or [])]
        self.min_content_length = min_content_length
        self.max_content_length = max_content_length
        self.blocked_content_types = blocked_content_types or []
        self.require_title = require_title

    def check(self, document: dict) -> tuple[bool, str]:
        """
        Check if a document passes content filters.

        Args:
            document: Document dict with 'content', 'title', 'content_type'

        Returns:
            Tuple of (allowed, reason)
        """
        content = document.get('content', '')
        title = document.get('title', '')
        content_type = document.get('content_type', '')

        # Check content length
        if len(content) < self.min_content_length:
            return False, f"Content too short: {len(content)} chars"

        if len(content) > self.max_content_length:
            return False, f"Content too long: {len(content)} chars"

        # Check title
        if self.require_title and not title.strip():
            return False, "Empty title"

        # Check content type
        for blocked in self.blocked_content_types:
            if blocked.lower() in content_type.lower():
                return False, f"Blocked content type: {content_type}"

        # Check keywords
        content_lower = content.lower()
        for keyword in self.blocked_keywords:
            if keyword in content_lower:
                return False, f"Contains blocked keyword: {keyword}"

        return True, "Content passes all filters"


def main():
    """CLI entry point for domain filtering."""
    import argparse
    import json

    parser = argparse.ArgumentParser(description="Filter documents by domain")
    parser.add_argument(
        "--config",
        help="YAML configuration file"
    )
    parser.add_argument(
        "--whitelist",
        nargs='+',
        help="Whitelist patterns"
    )
    parser.add_argument(
        "--blacklist",
        nargs='+',
        help="Blacklist patterns"
    )
    parser.add_argument(
        "--input",
        help="Input JSONL file with URLs"
    )
    parser.add_argument(
        "--output",
        help="Output JSONL file with filtered URLs"
    )
    parser.add_argument(
        "--url",
        help="Single URL to test"
    )

    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(levelname)s - %(message)s"
    )

    # Build config
    if args.config:
        config = DomainFilterConfig.from_yaml(args.config)
    else:
        config = DomainFilterConfig(
            whitelist=args.whitelist or [],
            blacklist=args.blacklist or []
        )

    domain_filter = DomainFilter(config)

    # Single URL test
    if args.url:
        result = domain_filter.check(args.url)
        print(f"\nURL: {args.url}")
        print(f"Domain: {result.domain}")
        print(f"Allowed: {result.allowed}")
        print(f"Reason: {result.reason}")
        if result.matched_rule:
            print(f"Matched rule: {result.matched_rule}")
        return

    # Batch processing
    if args.input:
        with open(args.input, 'r') as f:
            documents = [json.loads(line) for line in f if line.strip()]

        allowed, blocked = domain_filter.filter_urls(
            [doc['url'] for doc in documents]
        )

        print(f"\nFiltered {len(documents)} documents:")
        print(f"  Allowed: {len(allowed)}")
        print(f"  Blocked: {len(blocked)}")

        if args.output:
            allowed_docs = [d for d in documents if d['url'] in allowed]
            with open(args.output, 'w') as f:
                for doc in allowed_docs:
                    f.write(json.dumps(doc) + '\n')
            print(f"\nWrote {len(allowed_docs)} documents to {args.output}")


if __name__ == "__main__":
    main()
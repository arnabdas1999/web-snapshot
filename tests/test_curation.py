"""Tests for the curation module."""

import pytest

from src.curation.domain_filter import DomainFilter, DomainFilterConfig, ContentFilter


class TestDomainFilter:
    """Tests for DomainFilter."""

    @pytest.fixture
    def filter_with_whitelist(self):
        """Create a filter with whitelist."""
        config = DomainFilterConfig(
            whitelist=["*.gov", "stackoverflow.com"],
            blacklist=["*.facebook.com"],
            allow_subdomains=True
        )
        return DomainFilter(config)

    @pytest.fixture
    def filter_blacklist_only(self):
        """Create a filter with only blacklist."""
        config = DomainFilterConfig(
            whitelist=[],
            blacklist=["*.facebook.com", "*.twitter.com"],
            allow_subdomains=True
        )
        return DomainFilter(config)

    def test_whitelist_allowed(self, filter_with_whitelist):
        """Test URL that matches whitelist."""
        result = filter_with_whitelist.check("https://api.stackoverflow.com/questions")
        assert result.allowed is True

    def test_lookalike_domain_blocked(self, filter_with_whitelist):
        """Test a domain that only ends with a whitelisted name."""
        result = filter_with_whitelist.check("https://notstackoverflow.com/page")
        assert result.allowed is False

    def test_exact_match_without_subdomains(self):
        """Test subdomains are rejected when they are turned off."""
        domain_filter = DomainFilter(
            DomainFilterConfig(whitelist=["stackoverflow.com"], allow_subdomains=False)
        )
        assert domain_filter.check("https://stackoverflow.com/page").allowed is True
        assert domain_filter.check("https://api.stackoverflow.com/page").allowed is False

    def test_whitelist_blocked(self, filter_with_whitelist):
        """Test URL not in whitelist."""
        result = filter_with_whitelist.check("https://example.com/page")
        assert result.allowed is False
        assert "not in whitelist" in result.reason

    def test_blacklist_blocked(self, filter_with_whitelist):
        """Test URL in blacklist (blacklist overrides whitelist)."""
        result = filter_with_whitelist.check("https://m.facebook.com/page")
        assert result.allowed is False
        assert "blacklisted" in result.reason

    def test_blacklist_only_allowed(self, filter_blacklist_only):
        """Test URL allowed when not blacklisted."""
        result = filter_blacklist_only.check("https://example.com/page")
        assert result.allowed is True

    def test_blacklist_only_blocked(self, filter_blacklist_only):
        """Test URL blocked when blacklisted."""
        result = filter_blacklist_only.check("https://www.facebook.com/page")
        assert result.allowed is False

    def test_subdomain_matching(self, filter_with_whitelist):
        """Test subdomain matching."""
        # *.gov should match any .gov domain
        result = filter_with_whitelist.check("https://api.nasa.gov/data")
        assert result.allowed is True

        result = filter_with_whitelist.check("https://gov.uk/page")
        assert result.allowed is False  # gov.uk doesn't match *.gov

    def test_extract_domain(self, filter_with_whitelist):
        """Test domain extraction."""
        assert filter_with_whitelist.extract_domain("https://example.com/page") == "example.com"
        assert filter_with_whitelist.extract_domain("http://sub.example.com:8080/path") == "sub.example.com"
        assert filter_with_whitelist.extract_domain("invalid") == ""

    def test_filter_urls(self, filter_blacklist_only):
        """Test filtering multiple URLs."""
        urls = [
            "https://example.com/1",
            "https://facebook.com/2",
            "https://twitter.com/3",
            "https://github.com/4"
        ]
        allowed, blocked = filter_blacklist_only.filter_urls(urls)

        assert len(allowed) == 2
        assert len(blocked) == 2
        assert "https://example.com/1" in allowed
        assert "https://github.com/4" in allowed


class TestContentFilter:
    """Tests for ContentFilter."""

    @pytest.fixture
    def content_filter(self):
        """Create a content filter."""
        return ContentFilter(
            min_content_length=50,
            max_content_length=1000,
            blocked_keywords=["spam"],
            require_title=True
        )

    def test_content_too_short(self, content_filter):
        """Test rejection of short content."""
        allowed, reason = content_filter.check({
            "content": "Too short",
            "title": "Title"
        })
        assert allowed is False
        assert "too short" in reason

    def test_content_too_long(self, content_filter):
        """Test rejection of long content."""
        allowed, reason = content_filter.check({
            "content": "x" * 2000,
            "title": "Title"
        })
        assert allowed is False
        assert "too long" in reason

    def test_missing_title(self, content_filter):
        """Test rejection when title is required but missing."""
        allowed, reason = content_filter.check({
            "content": "This content is long enough to pass the length check",
            "title": ""
        })
        assert allowed is False
        assert "title" in reason.lower()

    def test_blocked_keyword(self, content_filter):
        """Test rejection due to blocked keyword."""
        allowed, reason = content_filter.check({
            "content": "This content is long enough but contains spam in the text",
            "title": "Title"
        })
        assert allowed is False
        assert "keyword" in reason.lower()

    def test_valid_content(self, content_filter):
        """Test acceptance of valid content."""
        allowed, reason = content_filter.check({
            "content": "This is a valid content with enough length for the test",
            "title": "Valid Title"
        })
        assert allowed is True
        assert reason == "Content passes all filters"

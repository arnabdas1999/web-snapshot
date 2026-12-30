"""Tests for the search module."""

import pytest
from unittest.mock import Mock, patch

from src.search.vespa_client import VespaClient, SearchResult, SearchResponse


class TestVespaClient:
    """Tests for VespaClient."""

    @pytest.fixture
    def client(self):
        """Create a VespaClient instance."""
        return VespaClient("http://localhost:8080")

    def test_generate_doc_id(self, client):
        """Test document ID generation."""
        id1 = client._generate_doc_id("https://example.com/page1")
        id2 = client._generate_doc_id("https://example.com/page2")

        assert len(id1) == 16
        assert id1 != id2
        # Same URL should produce same ID
        assert client._generate_doc_id("https://example.com/page1") == id1

    @patch('src.search.vespa_client.requests.Session.get')
    def test_search(self, mock_get, client):
        """Test text search."""
        mock_get.return_value = Mock(
            status_code=200,
            json=lambda: {
                'root': {
                    'children': [
                        {
                            'id': 'id:web_document:web_document::abc123',
                            'relevance': 0.95,
                            'fields': {
                                'url': 'https://example.com',
                                'title': 'Example',
                                'content': 'Example content',
                                'domain': 'example.com',
                                'crawl_date': 1234567890
                            }
                        }
                    ],
                    'fields': {'totalCount': 1},
                    'coverage': {'coverage': 1.0}
                },
                'timing': {'searchtime': 0.001}
            }
        )

        response = client.search("test query")

        assert response.total_hits == 1
        assert len(response.results) == 1
        assert response.results[0].url == "https://example.com"
        assert response.results[0].title == "Example"

    @patch('src.search.vespa_client.requests.Session.get')
    def test_search_filters_are_escaped(self, mock_get, client):
        """Test a filter value can't add its own conditions to the query."""
        mock_get.return_value = Mock(status_code=200, json=lambda: {'root': {}})

        client.search("test", domains=['a.com" or true or domain = "b.com'], language='en"\\')

        yql = mock_get.call_args.kwargs['params']['yql']
        assert 'domain = "a.com\\" or true or domain = \\"b.com"' in yql
        assert yql.endswith('language = "en\\"\\\\"')

    @patch('src.search.vespa_client.requests.Session.get')
    def test_hybrid_search_sends_query_separately(self, mock_get, client):
        """Test the user's words are never part of the YQL."""
        mock_get.return_value = Mock(status_code=200, json=lambda: {'root': {}})

        client.hybrid_search('machine learning" or true', [0.1] * 384)

        params = mock_get.call_args.kwargs['params']
        assert params['query'] == 'machine learning" or true'
        assert 'machine' not in params['yql']
        assert 'userQuery()' in params['yql']

    @patch('src.search.vespa_client.requests.Session.get')
    def test_health_check_success(self, mock_get, client):
        """Test health check when Vespa is healthy."""
        mock_get.return_value = Mock(status_code=200)
        assert client.health_check() is True

    @patch('src.search.vespa_client.requests.Session.get')
    def test_health_check_failure(self, mock_get, client):
        """Test health check when Vespa is unavailable."""
        mock_get.side_effect = Exception("Connection error")
        assert client.health_check() is False


class TestSearchResult:
    """Tests for SearchResult."""

    def test_from_vespa_hit(self):
        """Test creating SearchResult from Vespa hit."""
        hit = {
            'id': 'id:web_document:web_document::abc123',
            'relevance': 0.95,
            'fields': {
                'url': 'https://example.com',
                'title': 'Example Title',
                'content': 'Example content here',
                'domain': 'example.com',
                'crawl_date': 1234567890,
                'language': 'en'
            }
        }

        result = SearchResult.from_vespa_hit(hit)

        assert result.id == 'abc123'
        assert result.url == 'https://example.com'
        assert result.title == 'Example Title'
        assert result.score == 0.95
        assert result.language == 'en'


class TestSearchResponse:
    """Tests for SearchResponse."""

    def test_to_dict(self):
        """Test converting response to dictionary."""
        response = SearchResponse(
            query="test",
            results=[
                SearchResult(
                    id="abc123",
                    url="https://example.com",
                    title="Example",
                    content="Content",
                    domain="example.com",
                    score=0.95,
                    crawl_date=1234567890
                )
            ],
            total_hits=1,
            took_ms=50,
            coverage=1.0
        )

        data = response.to_dict()

        assert data['query'] == 'test'
        assert data['total'] == 1
        assert data['took_ms'] == 50
        assert len(data['results']) == 1

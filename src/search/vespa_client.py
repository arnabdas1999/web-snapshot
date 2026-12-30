"""
Vespa Client for Offline Web Snapshot

Provides a high-level interface for indexing and searching documents
in Vespa.
"""

import json
import logging
import hashlib
from typing import Optional, Iterator
from dataclasses import dataclass
from datetime import datetime

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

logger = logging.getLogger(__name__)


def _yql_string(value: str) -> str:
    """Quote a value for YQL so it can't change the query."""
    escaped = value.replace('\\', '\\\\').replace('"', '\\"')
    return f'"{escaped}"'


@dataclass
class SearchResult:
    """A single search result from Vespa."""
    id: str
    url: str
    title: str
    content: str
    domain: str
    score: float
    crawl_date: int
    language: Optional[str] = None
    content_type: Optional[str] = None
    quality_score: Optional[float] = None

    @classmethod
    def from_vespa_hit(cls, hit: dict) -> 'SearchResult':
        """Create SearchResult from Vespa hit response."""
        fields = hit.get('fields', {})
        # Vespa returns full ID like "id:web_document:web_document::88edaa27253782ca"
        # Extract just the user-defined docid part (after "::")
        full_id = hit.get('id', '')
        doc_id = full_id.split('::')[-1] if '::' in full_id else full_id
        return cls(
            id=doc_id,
            url=fields.get('url', ''),
            title=fields.get('title', ''),
            content=fields.get('content', ''),
            domain=fields.get('domain', ''),
            score=hit.get('relevance', 0.0),
            crawl_date=fields.get('crawl_date', 0),
            language=fields.get('language'),
            content_type=fields.get('content_type'),
            quality_score=fields.get('quality_score')
        )


@dataclass
class SearchResponse:
    """Complete search response from Vespa."""
    query: str
    results: list[SearchResult]
    total_hits: int
    took_ms: int
    coverage: float

    def to_dict(self) -> dict:
        """Convert to dictionary for JSON serialization."""
        return {
            'query': self.query,
            'results': [
                {
                    'id': r.id,
                    'url': r.url,
                    'title': r.title,
                    'content': r.content[:500] + '...' if len(r.content) > 500 else r.content,
                    'domain': r.domain,
                    'score': r.score,
                    'crawl_date': r.crawl_date,
                }
                for r in self.results
            ],
            'total': self.total_hits,
            'took_ms': self.took_ms,
            'coverage': self.coverage
        }


class VespaClient:
    """
    Client for interacting with Vespa search engine.

    Supports document indexing, text search, vector search, and hybrid search.

    Usage:
        client = VespaClient("http://localhost:19080")  # Vespa port

        # Index a document
        client.index_document({
            "url": "https://example.com",
            "title": "Example",
            "content": "Example content...",
            "domain": "example.com"
        })

        # Search
        response = client.search("machine learning")
        for result in response.results:
            print(result.title)
    """

    def __init__(
        self,
        app_url: str = "http://localhost:19080",
        content_cluster_name: str = "web_documents",
        timeout: int = 30,
        max_retries: int = 3
    ):
        """
        Initialize the Vespa client.

        Args:
            app_url: Base URL for Vespa application
            content_cluster_name: Name of the content cluster
            timeout: Request timeout in seconds
            max_retries: Number of retries for failed requests
        """
        self.app_url = app_url.rstrip('/')
        self.content_cluster_name = content_cluster_name
        self.timeout = timeout

        # Setup session with retry
        self.session = requests.Session()
        retry_strategy = Retry(
            total=max_retries,
            backoff_factor=0.5,
            status_forcelist=[500, 502, 503, 504]
        )
        adapter = HTTPAdapter(max_retries=retry_strategy)
        self.session.mount("http://", adapter)
        self.session.mount("https://", adapter)

    def _generate_doc_id(self, url: str) -> str:
        """Generate a unique document ID from URL."""
        return hashlib.sha256(url.encode()).hexdigest()[:16]

    def health_check(self) -> bool:
        """Check if Vespa is healthy."""
        try:
            response = self.session.get(
                f"{self.app_url}/ApplicationStatus",
                timeout=5
            )
            return response.status_code == 200
        except Exception as e:
            logger.error(f"Health check failed: {e}")
            return False

    def index_document(
        self,
        document: dict,
        embedding: Optional[list[float]] = None,
        auto_id: bool = True
    ) -> bool:
        """
        Index a single document.

        Args:
            document: Document fields (url, title, content, domain, etc.)
            embedding: Optional pre-computed embedding vector
            auto_id: If True, generate ID from URL

        Returns:
            True if successful
        """
        doc_id = self._generate_doc_id(document['url']) if auto_id else document.get('id')

        # Prepare document for Vespa
        vespa_doc = {
            'put': f'id:web_document:web_document::{doc_id}',
            'fields': {}
        }

        # Copy fields
        for key, value in document.items():
            if key == 'id':
                continue
            vespa_doc['fields'][key] = value

        # Add embedding if provided
        if embedding:
            vespa_doc['fields']['embedding'] = embedding

        # Compute derived fields
        if 'content' in document and 'content_length' not in document:
            vespa_doc['fields']['content_length'] = len(document['content'])

        try:
            response = self.session.post(
                f"{self.app_url}/document/v1/web_document/web_document/docid/{doc_id}",
                json={"fields": vespa_doc['fields']},
                timeout=self.timeout
            )
            response.raise_for_status()
            return True
        except Exception as e:
            logger.error(f"Failed to index document {doc_id}: {e}")
            return False

    def index_batch(
        self,
        documents: list[dict],
        embeddings: Optional[list[list[float]]] = None
    ) -> tuple[int, int]:
        """
        Index multiple documents in batch.

        Args:
            documents: List of documents
            embeddings: Optional list of embeddings (parallel to documents)

        Returns:
            Tuple of (success_count, failure_count)
        """
        success = 0
        failure = 0

        for i, doc in enumerate(documents):
            emb = embeddings[i] if embeddings else None
            if self.index_document(doc, emb):
                success += 1
            else:
                failure += 1

        return success, failure

    def search(
        self,
        query: str,
        ranking: str = "text-search",
        limit: int = 10,
        offset: int = 0,
        domains: Optional[list[str]] = None,
        language: Optional[str] = None,
        timeout: Optional[int] = None
    ) -> SearchResponse:
        """
        Perform a text search using BM25.

        Args:
            query: Search query
            ranking: Ranking profile to use
            limit: Maximum number of results
            offset: Result offset for pagination
            domains: Optional list of domains to filter
            language: Optional language filter
            timeout: Query timeout in milliseconds

        Returns:
            SearchResponse object
        """
        # Build YQL query - use userQuery() to search default fieldset
        yql = 'select * from web_document where userQuery()'

        # Add domain filter
        if domains:
            domain_filter = ' or '.join([f'domain = {_yql_string(d)}' for d in domains])
            yql += f' and ({domain_filter})'

        # Add language filter
        if language:
            yql += f' and language = {_yql_string(language)}'

        # Build request - pass query separately for default search
        params = {
            'yql': yql,
            'query': query,
            'ranking': ranking,
            'hits': limit,
            'offset': offset,
        }

        if timeout:
            params['timeout'] = f'{timeout}ms'

        try:
            response = self.session.get(
                f"{self.app_url}/search/",
                params=params,
                timeout=self.timeout
            )
            response.raise_for_status()
            data = response.json()

            root = data.get('root', {})
            children = root.get('children', [])

            results = []
            for hit in children:
                try:
                    results.append(SearchResult.from_vespa_hit(hit))
                except Exception as hit_error:
                    logger.warning(f"Failed to parse hit: {hit_error}")

            return SearchResponse(
                query=query,
                results=results,
                total_hits=root.get('fields', {}).get('totalCount', len(results)),
                took_ms=int(data.get('timing', {}).get('searchtime', 0) * 1000),
                coverage=root.get('coverage', {}).get('coverage', 1.0) if root.get('coverage') else 1.0
            )
        except requests.exceptions.RequestException as e:
            logger.error(f"Request failed: {e}")
            return SearchResponse(
                query=query,
                results=[],
                total_hits=0,
                took_ms=0,
                coverage=0.0
            )
        except Exception as e:
            logger.error(f"Search failed: {e}", exc_info=True)
            return SearchResponse(
                query=query,
                results=[],
                total_hits=0,
                took_ms=0,
                coverage=0.0
            )

    def vector_search(
        self,
        query_embedding: list[float],
        limit: int = 10,
        approximate: bool = True,
        target_hits: int = 100
    ) -> SearchResponse:
        """
        Perform semantic vector search.

        Args:
            query_embedding: Query embedding vector
            limit: Maximum number of results
            approximate: Use approximate nearest neighbor (faster)
            target_hits: Number of candidates for ANN

        Returns:
            SearchResponse object
        """
        if approximate:
            # Use HNSW approximate nearest neighbor
            yql = f'select * from web_document where {{targetHits:{target_hits}}}nearestNeighbor(embedding, query_embedding)'
        else:
            # Exact nearest neighbor (slower)
            yql = 'select * from web_document where nearestNeighbor(embedding, query_embedding)'

        params = {
            'yql': yql,
            'ranking': 'semantic',
            'hits': limit,
            'ranking.features.query(query_embedding)': query_embedding
        }

        try:
            response = self.session.get(
                f"{self.app_url}/search/",
                params=params,
                timeout=self.timeout
            )
            response.raise_for_status()
            data = response.json()

            results = [
                SearchResult.from_vespa_hit(hit)
                for hit in data.get('root', {}).get('children', [])
            ]

            return SearchResponse(
                query='(vector search)',
                results=results,
                total_hits=data.get('root', {}).get('fields', {}).get('totalCount', 0),
                took_ms=data.get('timing', {}).get('searchtime', 0) * 1000,
                coverage=data.get('root', {}).get('coverage', {}).get('coverage', 1.0)
            )
        except Exception as e:
            logger.error(f"Vector search failed: {e}")
            return SearchResponse(
                query='(vector search)',
                results=[],
                total_hits=0,
                took_ms=0,
                coverage=0.0
            )

    def hybrid_search(
        self,
        query: str,
        query_embedding: list[float],
        limit: int = 10,
        domains: Optional[list[str]] = None,
        text_weight: float = 0.7,
        vector_weight: float = 0.3
    ) -> SearchResponse:
        """
        Perform hybrid search combining text and vector search.

        Args:
            query: Text query
            query_embedding: Query embedding vector
            limit: Maximum number of results
            domains: Optional domain filter
            text_weight: Weight for text search component
            vector_weight: Weight for vector search component

        Returns:
            SearchResponse object
        """
        # Build hybrid query
        yql = '''
        select * from web_document where
        ({targetHits:100}nearestNeighbor(embedding, query_embedding))
        and userQuery()
        '''

        if domains:
            domain_filter = ' or '.join([f'domain = {_yql_string(d)}' for d in domains])
            yql += f' and ({domain_filter})'

        params = {
            'yql': yql,
            'query': query,
            'ranking': 'hybrid',
            'hits': limit,
            'ranking.features.query(query_embedding)': query_embedding
        }

        try:
            response = self.session.get(
                f"{self.app_url}/search/",
                params=params,
                timeout=self.timeout
            )
            response.raise_for_status()
            data = response.json()

            results = [
                SearchResult.from_vespa_hit(hit)
                for hit in data.get('root', {}).get('children', [])
            ]

            return SearchResponse(
                query=query,
                results=results,
                total_hits=data.get('root', {}).get('fields', {}).get('totalCount', 0),
                took_ms=data.get('timing', {}).get('searchtime', 0) * 1000,
                coverage=data.get('root', {}).get('coverage', {}).get('coverage', 1.0)
            )
        except Exception as e:
            logger.error(f"Hybrid search failed: {e}")
            return SearchResponse(
                query=query,
                results=[],
                total_hits=0,
                took_ms=0,
                coverage=0.0
            )

    def get_document(self, doc_id: str) -> Optional[dict]:
        """Get a document by ID."""
        try:
            response = self.session.get(
                f"{self.app_url}/document/v1/web_document/web_document/docid/{doc_id}",
                timeout=self.timeout
            )
            if response.status_code == 200:
                return response.json()
            return None
        except Exception as e:
            logger.error(f"Failed to get document {doc_id}: {e}")
            return None

    def delete_document(self, doc_id: str) -> bool:
        """Delete a document by ID."""
        try:
            response = self.session.delete(
                f"{self.app_url}/document/v1/web_document/web_document/docid/{doc_id}",
                timeout=self.timeout
            )
            return response.status_code in (200, 404)
        except Exception as e:
            logger.error(f"Failed to delete document {doc_id}: {e}")
            return False

    def get_stats(self) -> dict:
        """Get index statistics."""
        try:
            # Get document count
            yql = 'select * from web_document limit 0'
            response = self.session.get(
                f"{self.app_url}/search/",
                params={'yql': yql},
                timeout=self.timeout
            )
            data = response.json()
            total_docs = data.get('root', {}).get('fields', {}).get('totalCount', 0)

            return {
                'total_documents': total_docs,
                'status': 'healthy'
            }
        except Exception as e:
            logger.error(f"Failed to get stats: {e}")
            return {
                'total_documents': 0,
                'status': 'error',
                'error': str(e)
            }
# Offline Web Snapshot Service

An offline, self-hosted web search service built on Common Crawl data and Vespa. Designed for regulated entities that require complete data isolation with zero external network access during query time.

## Overview

This service provides a "Web Snapshot" capability that enables AI systems to perform web-grounded responses without any risk of data exfiltration. The entire web corpus is hosted within your private infrastructure — no external calls are made during search or document viewing.

### Key Features

- **Zero External Access**: No network calls during search or document viewing — complete air-gap compatibility
- **Offline Document Viewer**: Search results open in a local reader-view — no need to visit external URLs
- **Curated Snapshots**: Domain whitelisting/blacklisting for regulated industries
- **Quality Filtering**: Automatic removal of spam, adult content, and low-quality pages
- **Hybrid Search**: Combines BM25 text search with semantic vector search
- **Scalable Architecture**: Handles millions to billions of documents
- **Self-Hosted**: Full control over data, infrastructure, and updates

## Follow a query through the snapshot

After ingesting a crawl, try `GET /search?q=machine+learning&limit=10` against the local API. Pick a result and request `GET /documents/{id}` with its document ID. The document reflects the indexed crawl, so it can differ from the live page.

- The [ingestion pipeline](src/ingestion/ingestion_pipeline.py) prepares the searchable corpus.
- The [API](src/search/api.py) handles requests and the [Vespa client](src/search/vespa_client.py) queries the index.
- If the expected page is missing, check the crawl coverage and ingestion results first. [Search tests](tests/test_search.py) cover the query side.

## Architecture

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                        OFFLINE WEB SNAPSHOT SERVICE                         │
├─────────────────────────────────────────────────────────────────────────────┤
│                                                                             │
│  ┌─────────────────┐                                                        │
│  │  Common Crawl   │  (One-time or periodic ingestion)                      │
│  │  WET/WARC Files │                                                        │
│  └────────┬────────┘                                                        │
│           │                                                                 │
│           ▼                                                                 │
│  ┌─────────────────┐     ┌─────────────────┐     ┌─────────────────┐        │
│  │   Ingestion     │────▶│   Curation      │────▶│   Embedding     │        │
│  │   Pipeline      │     │   Layer         │     │   Service       │        │
│  │                 │     │                 │     │                 │        │
│  │ - Download WET  │     │ - Domain filter │     │ - Sentence      │        │
│  │ - Parse WARC    │     │ - PII detection │     │   Transformers  │        │
│  │ - Extract text  │     │ - Content clean │     │ - Batch process │        │
│  └─────────────────┘     └─────────────────┘     └────────┬────────┘        │
│                                                           │                 │
│                                                           ▼                 │
│  ┌─────────────────┐     ┌─────────────────┐     ┌─────────────────┐        │
│  │   AI/App        │────▶│   Search API    │◀────│   Vespa         │        │
│  │   Consumer      │     │   (REST + UI)   │     │   Cluster       │        │
│  │                 │     │                 │     │                 │        │
│  │ - Query         │     │ - Text search   │     │ - BM25 index    │        │
│  │ - Grounding     │     │ - Vector search │     │ - Vector store  │        │
│  │ - RAG           │     │ - Doc viewer    │     │ - Ranking       │        │
│  └─────────────────┘     └─────────────────┘     └─────────────────┘        │
│                                                                             │
└─────────────────────────────────────────────────────────────────────────────┘
```

## Quick Start (Complete Setup Guide)

### Prerequisites

- **Docker & Docker Compose** — for running Vespa
- **Python 3.10+** — for ingestion and API
- **Storage** — 10GB+ for a small test, 100GB+ for a useful snapshot, 1TB+ for medium-scale

### Step 1: Clone and Install Dependencies

```bash
git clone <repo-url> web-snapshot
cd web-snapshot

# Create a virtual environment
python -m venv venv
source venv/bin/activate

# Install dependencies
pip install -r requirements.txt
```

For full dependencies (including PyTorch, spaCy, pandas):

```bash
pip install -r requirements-full.txt
```

### Step 2: Start Vespa

```bash
docker compose up -d vespa
```

Wait for Vespa to be ready:

```bash
# Check health (returns "Vespa" JSON when ready)
curl http://localhost:19071/status
```

Vespa startup typically takes 30-60 seconds. If it fails, check memory — Vespa needs at least 4GB RAM.

### Step 3: Deploy the Vespa Schema

```bash
python scripts/deploy_schema.py
```

This waits for Vespa to be healthy, then deploys the document schema and ranking profiles. You only need to run this once (or after any schema changes).

### Step 4: Download and Ingest Common Crawl Data

You have two options for ingestion: **curated domain filtering** or **general quality filtering**.

#### Option A: Curated Domain Ingestion (Recommended)

Downloads Common Crawl data and indexes only pages from specific high-quality domains:

```bash
# Index programming + education sites (default)
python scripts/ingest_curated.py --category programming --segments 10 --limit 5000

# Index a specific category
python scripts/ingest_curated.py --category cloud --segments 10 --limit 2000
python scripts/ingest_curated.py --category databases --segments 10 --limit 2000
python scripts/ingest_curated.py --category government --segments 20 --limit 5000
python scripts/ingest_curated.py --category education --segments 20 --limit 5000

# Index specific domains
python scripts/ingest_curated.py --domains "stackoverflow.com,docs.python.org,github.com" --segments 10 --limit 3000
```

Available categories:

| Category | Domains Included |
|----------|-----------------|
| `programming` | stackoverflow.com, docs.python.org, developer.mozilla.org, react.dev, github.com, and 11 more |
| `cloud` | aws.amazon.com, docs.aws.amazon.com, cloud.google.com, docs.microsoft.com, azure.microsoft.com |
| `databases` | postgresql.org, mongodb.com, redis.io, mysql.com |
| `government` | All `.gov` domains |
| `education` | All `.edu` domains |

#### Option B: General Quality-Filtered Ingestion

Downloads Common Crawl data and indexes pages that pass quality filters (no domain restriction):

```bash
python scripts/ingest_real_data.py --segments 1 --limit 1000
```

This applies quality checks: skips adult/spam/gambling domains, very short content, low text-to-noise ratio, and garbage titles.

#### Choosing Between WET and WARC Files

Both ingestion scripts support a `--file-type` flag:

```bash
# WARC files (default) — full HTML, better content extraction via trafilatura
python scripts/ingest_curated.py --file-type warc --segments 10 --limit 5000

# WET files — pre-extracted plain text, smaller and faster
python scripts/ingest_curated.py --file-type wet --segments 10 --limit 5000
```

| Feature | WARC | WET |
|---------|------|-----|
| Content quality | High (main article extracted via trafilatura) | Lower (raw text with nav/sidebar noise) |
| Title extraction | From HTML `<title>` tag | Heuristic from first content lines |
| File size | ~2x larger | Smaller |
| Processing speed | Slower (HTML parsing) | Faster |
| **Recommended** | **Yes** | For quick testing |

#### Using Already-Downloaded Files

If you've already downloaded files and want to re-process them without re-downloading:

```bash
python scripts/ingest_curated.py --skip-download --file-type warc --limit 5000
python scripts/ingest_real_data.py --skip-download --file-type wet --limit 1000
```

#### Downloading Files Separately

You can download Common Crawl files first, then ingest later:

```bash
# List available crawls
python -m src.ingestion.download --list-crawls

# Download specific crawl segments
python -m src.ingestion.download --crawl CC-MAIN-2024-10 --type wet --segments 5 --output data/raw
python -m src.ingestion.download --crawl CC-MAIN-2024-10 --type warc --segments 5 --output data/raw

# Show stats for a crawl
python -m src.ingestion.download --crawl CC-MAIN-2024-10 --stats
```

### Step 5: Start the Search API

```bash
python -m src.search.api --host 0.0.0.0 --port 8080 --vespa-url http://localhost:19080
```

Or use the convenience script:

```bash
./start.sh start
```

### Step 6: Search and Browse

Open **http://localhost:8080** in your browser. You'll see the search UI.

- **Search** for any keyword — results are served entirely from your local Vespa index
- **Click a result** — it opens in the offline document viewer (new tab), displaying the full content locally
- **No external network calls** are made during search or viewing

### Step 7: (Optional) Enable Monthly Data Refresh

Common Crawl releases a new crawl every month. To automatically refresh your data with the latest crawl:

```bash
# Install the monthly cron job (runs on the 5th of each month at 2:00 AM)
./scripts/setup_cron.sh

# Customize segment/limit counts
SEGMENTS=50 LIMIT=20000 ./scripts/setup_cron.sh

# Verify the cron job is installed
crontab -l
```

This will:
1. Clear existing Vespa data
2. Detect the latest Common Crawl ID (e.g., `CC-MAIN-2025-04`)
3. Download and index the new data
4. Log output to `logs/monthly_refresh_YYYYMMDD_HHMMSS.log`

To run manually (useful for testing):

```bash
# Dry run - see what would happen without making changes
./scripts/monthly_refresh.sh --dry-run

# Actually run the refresh
./scripts/monthly_refresh.sh

# Run with custom limits
SEGMENTS=10 LIMIT=5000 ./scripts/monthly_refresh.sh
```

To remove the cron job:

```bash
./scripts/setup_cron.sh --remove
```

## Components

### 1. Ingestion Pipeline (`src/ingestion/`)

Downloads and processes Common Crawl data:

- **`download.py`** — `CommonCrawlDownloader` class. Downloads WET/WARC/WAT segments from Common Crawl's S3 bucket via HTTPS. Supports listing available crawls, parallel downloads, and crawl statistics.
- **`parser.py`** — Three parsers:
  - `WETParser` — Parses WET (plain text) files. Strips WARC headers, cleans content, extracts titles heuristically.
  - `WARCParser` — Parses WARC (full HTML) files using `warcio`. Extracts main content via `trafilatura` with `favor_precision=True` (skips nav/sidebar/footer) or falls back to BeautifulSoup. Only processes HTTP 200 text/html responses.
  - `BatchParser` — Wraps either parser for batch directory processing.
- **`WebDocument`** dataclass — Holds `url`, `title`, `content`, `html`, `domain`, `crawl_date`, `content_type`, `language`, `metadata`.

### 2. Curation Layer (`src/curation/`)

Filters and curates content for regulated environments:

- **`domain_filter.py`** — `DomainFilter` (whitelist/blacklist with wildcard and subdomain matching) and `ContentFilter` (content length, title presence, blocked keywords).
- **`pii_detector.py`** — `PIIDetector` (regex-based + optional Microsoft Presidio) for detecting/masking emails, phone numbers, SSNs, credit cards, IP addresses. `DocumentPIIProcessor` applies PII masking across document fields.

Configuration is in `config/curation.yaml`:

```yaml
blacklist:
  - "*.facebook.com"
  - "*.twitter.com"
  - "*.instagram.com"

pii_detection:
  mask_emails: true
  mask_phones: true
  mask_ssn: true
  mask_credit_cards: true
```

### 3. Embedding Service (`src/embeddings/`)

Generates vector embeddings for semantic search:

- **`encoder.py`** — `EmbeddingEncoder` (wraps SentenceTransformer) and `DocumentEmbedder` (combines title + content with templates).

Supported models:

| Model | Dimensions | Speed |
|-------|-----------|-------|
| `all-MiniLM-L6-v2` | 384 | Fast |
| `all-mpnet-base-v2` | 768 | Medium |
| `e5-large-v2` | 1024 | Slow |
| `paraphrase-multilingual-MiniLM-L12-v2` | 384 | Multilingual |

### 4. Vespa Search Engine (`config/vespa/`)

Distributed search engine with hybrid capabilities:

- **BM25 Text Search** — Keyword matching with weighted ranking: `bm25(title)*3.0 + bm25(content) + bm25(url)*0.5`
- **Vector Search** — Semantic similarity via HNSW approximate nearest neighbor
- **Hybrid Ranking** — Combines text + vector scores: `0.7 * text-search + 0.3 * semantic`
- **Ranking profiles**: `text-search`, `fresh`, `quality`, `semantic`, `hybrid`

Document schema fields:

| Field | Type | Notes |
|-------|------|-------|
| `url` | string | BM25 indexed |
| `title` | string | BM25 indexed, 3x weight in text ranking |
| `content` | string | BM25 indexed |
| `domain` | string | Attribute, fast-search for filtering |
| `content_length` | int | Attribute |
| `crawl_date` | long | Attribute |
| `language` | string | Attribute |
| `embedding` | tensor<float>(x[384]) | HNSW index for vector search |

### 5. Search API (`src/search/`)

REST API + Web UI for querying the snapshot:

- **`api.py`** — FastAPI application serving the REST API and static web UI
- **`vespa_client.py`** — Vespa HTTP client wrapper (index, search, vector search, hybrid search, CRUD)
- **`static/index.html`** — Search interface with dark theme
- **`static/viewer.html`** — Offline document viewer (reader-view style, light theme)

#### Offline Document Viewer

When you click a search result, it opens the **local document viewer** instead of navigating to the external URL. The viewer:

- Fetches the full document content from `/documents/{doc_id}` on your local API
- Displays title, domain, crawl date, and formatted content
- Shows the original URL as a reference link (clearly marked as external)
- Opens in a new tab so search results are preserved

This means the service works fully offline — no external network access is needed to read documents.

## API Reference

### Search Endpoints

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/search` | GET | Text search (BM25) with query params |
| `/search/text` | POST | Text search with full options |
| `/search/semantic` | POST | Vector similarity search |
| `/search/hybrid` | POST | Combined text + vector search |
| `/documents/{id}` | GET | Fetch full document by ID |
| `/documents/{id}` | DELETE | Delete a document |
| `/stats` | GET | Index statistics |
| `/domains` | GET | List indexed domains |
| `/health` | GET | Service health check |
| `/ready` | GET | Readiness check (includes Vespa) |
| `/metrics` | GET | Prometheus metrics |

### Search Examples

```bash
# Simple text search
curl "http://localhost:8080/search?q=machine+learning&limit=10"

# Search with domain filter and ranking
curl "http://localhost:8080/search?q=python+async&limit=10&domain=stackoverflow.com&ranking=quality"

# Paginated results
curl "http://localhost:8080/search?q=postgres&limit=10&offset=10"

# Fetch a specific document
curl "http://localhost:8080/documents/88edaa27253782ca"

# Semantic search (requires pre-computed 384-dim embedding)
curl -X POST "http://localhost:8080/search/semantic" \
  -H "Content-Type: application/json" \
  -d '{"query_embedding": [...], "limit": 10}'
```

### Response Format

```json
{
  "query": "python logging",
  "results": [
    {
      "id": "88edaa27253782ca",
      "url": "https://docs.python.org/3/howto/logging.html",
      "title": "Logging HOWTO",
      "content": "This page contains tutorial material...",
      "domain": "docs.python.org",
      "score": 12.94,
      "crawl_date": 1712000000,
      "language": null
    }
  ],
  "total": 42,
  "took_ms": 23,
  "coverage": 1.0
}
```

## Project Structure

```
web-snapshot/
├── README.md
├── docker-compose.yml            # Vespa service definition
├── Dockerfile.api                # API container
├── Dockerfile.embedding          # Embedding service container
├── Dockerfile.ingestion          # Ingestion pipeline container
├── requirements.txt              # Core dependencies
├── requirements-full.txt         # Full dependencies (torch, spacy, pandas)
├── start.sh                      # CLI orchestrator (start/stop/logs/status/demo)
├── config/
│   ├── curation.yaml             # Domain filters, PII settings, quality thresholds
│   └── vespa/
│       ├── application.xml       # Vespa application wrapper
│       ├── services.xml          # Vespa service topology
│       └── schemas/
│           └── web_document.sd   # Vespa document schema + ranking profiles
├── data/
│   └── raw/                      # Downloaded Common Crawl files
│       └── CC-MAIN-2024-10/
│           ├── warc/
│           └── wet/
├── scripts/
│   ├── deploy_schema.py          # Deploy Vespa schema
│   ├── ingest_curated.py         # Domain-filtered ingestion
│   └── ingest_real_data.py       # Quality-filtered ingestion
├── src/
│   ├── ingestion/
│   │   ├── download.py           # Common Crawl downloader
│   │   └── parser.py             # WET/WARC/Batch parsers
│   ├── curation/
│   │   ├── domain_filter.py      # Domain whitelist/blacklist + content filter
│   │   └── pii_detector.py       # PII detection & masking (regex + Presidio)
│   ├── embeddings/
│   │   └── encoder.py            # Sentence-transformers embedding generation
│   ├── search/
│   │   ├── api.py                # FastAPI REST API + web UI serving
│   │   ├── vespa_client.py       # Vespa HTTP client wrapper
│   │   └── static/
│   │       ├── index.html        # Search interface
│   │       └── viewer.html       # Offline document viewer
│   └── utils/
│       └── config.py             # YAML config loader, ServiceConfig
└── tests/
    ├── test_curation.py
    └── test_search.py
```

## Scaling Guide

| Snapshot Size | Documents | Storage | Vespa Nodes | RAM per Node |
|---------------|-----------|---------|-------------|--------------|
| Small | 10M | ~100GB | 1 | 16GB |
| Medium | 100M | ~1TB | 3 | 32GB |
| Large | 1B | ~10TB | 10 | 64GB |
| Full Crawl | 3B+ | ~30TB | 30+ | 128GB |

## Curation for Regulated Entities

### Healthcare (HIPAA)

```bash
python scripts/ingest_curated.py \
  --domains "ncbi.nlm.nih.gov,fda.gov,who.int,cdc.gov,nih.gov" \
  --segments 20 --limit 10000
```

### Finance (SOC2/PCI)

```bash
python scripts/ingest_curated.py \
  --domains "sec.gov,federalreserve.gov,bis.org" \
  --segments 20 --limit 10000
```

### Legal/Government

```bash
python scripts/ingest_curated.py \
  --category government --segments 30 --limit 20000
```

## Security Considerations

1. **Network Isolation**: Deploy in VPC with no internet gateway — the service works fully offline after ingestion
2. **Access Control**: Add API key authentication for search endpoints in production
3. ****: All queries are logged; add custom audit trails for compliance
4. **Data Encryption**: Encrypt data at rest and in transit
5. **PII Handling**: Automatic detection and masking of emails, phones, SSNs, credit cards via the curation layer

## Using the Orchestrator Script

The `start.sh` script provides convenience commands:

```bash
# Start everything (Vespa + API)
./start.sh start

# Stop all services
./start.sh stop

# View logs
./start.sh logs [vespa]

# Check status
./start.sh status

# Load 5 sample documents for testing
./start.sh demo
```

## Troubleshooting

### Common Issues

| Issue | Solution |
|-------|----------|
| Vespa won't start | Check Docker has 4GB+ RAM allocated |
| `address already in use` on port 8080 | Kill existing process: `lsof -ti:8080 \| xargs kill -9` |
| Vespa health check fails | Wait 30-60s for startup; check `docker compose logs ves` |
| Schema deployment fails | Ensure Vespa is healthy: `curl http://localhost:19071/status` |
| No search results | Run ingestion first; verify with `curl http://localhost:8080/stats` |
| Content has navigation/sidebar noise | Use `--file-type warc` for better extraction via trafilatura |
| Clicking search results shows "Not Found" | Ensure the API server is running with the `/viewer.html` route |

### Checking Logs

```bash
# Vespa logs
docker compose logs -f vespa

# API logs (if running in foreground)
# Ctrl+C to stop, or check terminal output

# Check service status
./start.sh status
```

## Ports

| Port | Service |
|------|---------|
| `8080` | Search API + Web UI |
| `19071` | Vespa Config Server |
| `19080` | Vespa Search Endpoint |
| `19050` | Vespa Document API |

---

## TODO

This project is currently a **working prototype/MVP**. The following gaps need to be addressed before production deployment.

### Security

- [ ] **Authentication & Authorization** — All API endpoints are currently open. Add API key or OAuth2 authentication to search and document endpoints.
- [ ] **CORS hardening** — `allow_origins=["*"]` in FastAPI middleware. Restrict to known origins in production.
- [ ] **HTTPS/TLS** — No TLS termination. Add reverse proxy (nginx/Caddy) or enable TLS in uvicorn.
- [ ] **Secrets management** — Vespa URL and other config are hardcoded or passed as CLI args. Use environment variables with a secrets manager (Vault, AWS Secrets Manager).

### Reliability

- [ ] **Ingestion checkpoint/resume** — If ingestion is interrupted, it restarts from scratch. Add checkpoint tracking (last processed file + offset) so it can resume.
- [ ] **Backup & restore** — No backup strategy for Vespa data. Add automated Vespa snapshot backups and a restore procedure.
- [ ] **Ranking profiles** — The `fresh` and `quality` ranking profiles are placeholders (identical to `text-search`). Implement actual fresh-ness and quality-weighted ranking.
- [ ] **Embedding pipeline integration** — Embedding generation exists as a standalone module but isn't wired into the ingestion scripts. Documents indexed without embeddings can't use semantic/hybrid search.

### Testing & CI/CD

- [ ] **Integration tests** — Only unit tests exist for curation and search client. Add integration tests for the full pipeline (download → parse → index → search → view).
- [ ] **API tests** — No tests for the FastAPI endpoints. Add test coverage for all search, document, and health endpoints using `httpx.AsyncClient`.
- [ ] **Ingestion tests** — No tests for WET/WARC parsing, quality filtering, or domain matching with real sample data.
- [ ] **CI pipeline** — No CI/CD configuration. Add GitHub Actions (or equivalent) for lint, test, and build on push/PR.
- [ ] **Test coverage tracking** — No coverage measurement. Add `pytest-cov` and enforce a minimum threshold.

### Operations

- [ ] **Docker Compose for all services** — Only Vespa is defined in `docker-compose.yml`. Add API, ingestion, and embedding services so the full stack can be started with one command.
- [ ] **Environment-specific config** — No dev/staging/prod configuration separation. Add config profiles or environment variable overrides.
- [ ] **Rate limiting** — No rate limiting on API endpoints. Add rate limiting (e.g., `slowapi`) to prevent abuse.
- [ ] **Alerting & monitoring** — Prometheus metrics exist (`/metrics`) but there are no alert rules, dashboards, or health monitoring setup. Add Grafana dashboard and alerting rules.
- [ ] **Curation layer in ingestion** — PII detector and domain filter exist as modules but aren't wired into the ingestion scripts. Integrate so documents are automatically filtered/masked during indexing.
- [ ] **Structured logging** — Add JSON structured logging with correlation IDs for production debugging.

### Data Integrity

- [ ] **Input validation** — No validation on content being indexed (malformed URLs, empty fields, encoding issues). Add schema validation before indexing.
- [ ] **API versioning** — No API versioning. Add `/v1/` prefix to all endpoints so future changes don't break consumers.
- [ ] **Document ID collision risk** — IDs are SHA-256 truncated to 16 hex chars (64 bits). At 1M+ documents, collision probability becomes non-trivial. Consider using full hash or UUID.

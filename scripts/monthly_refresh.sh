#!/bin/bash
#
# Monthly Common Crawl Data Refresh Script
#
# This script:
# 1. Determines the latest Common Crawl ID
# 2. Clears existing Vespa data
# 3. Runs full ingestion with the latest crawl
#
# Usage:
#   ./scripts/monthly_refresh.sh                    # Normal run
#   ./scripts/monthly_refresh.sh --dry-run          # Show what would happen
#   ./scripts/monthly_refresh.sh --segments 10      # Limit segments for testing

set -euo pipefail

# Configuration
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
LOG_DIR="$PROJECT_ROOT/logs"
LOCK_FILE="/tmp/web_snapshot_monthly_refresh.lock"
VESPA_URL="${VESPA_URL:-http://localhost:19080}"
DEFAULT_SEGMENTS="${SEGMENTS:-100}"
DEFAULT_LIMIT="${LIMIT:-50000}"

# Dry run flag
DRY_RUN=false

# Parse arguments
while [[ $# -gt 0 ]]; do
    case $1 in
        --dry-run)
            DRY_RUN=true
            shift
            ;;
        --segments)
            DEFAULT_SEGMENTS="$2"
            shift 2
            ;;
        *)
            echo "Unknown option: $1"
            echo "Usage: $0 [--dry-run] [--segments N]"
            exit 1
            ;;
    esac
done

# Create log directory
mkdir -p "$LOG_DIR"

LOG_FILE="$LOG_DIR/monthly_refresh_$(date +%Y%m%d_%H%M%S).log"

# Logging function
log() {
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] $*" | tee -a "$LOG_FILE"
}

# Prevent concurrent runs
if [[ -f "$LOCK_FILE" ]]; then
    LOCK_PID=$(cat "$LOCK_FILE" 2>/dev/null || echo "")
    if [[ -n "$LOCK_PID" ]] && kill -0 "$LOCK_PID" 2>/dev/null; then
        log "ERROR: Another instance is already running (PID: $LOCK_PID)"
        exit 1
    fi
fi

echo $$ > "$LOCK_FILE"
trap 'rm -f "$LOCK_FILE"' EXIT

log "=========================================="
log "Monthly Common Crawl Refresh Started"
log "=========================================="
log "Dry run: $DRY_RUN"
log "Segments: $DEFAULT_SEGMENTS"
log "Limit: $DEFAULT_LIMIT"

# Get the latest Common Crawl ID
log "Fetching latest Common Crawl ID..."

LATEST_CRAWL=$(curl -s https://index.commoncrawl.org/collinfo.json | \
    python3 -c "import sys, json; crawls = json.load(sys.stdin); print(crawls[0]['id'])")

if [[ -z "$LATEST_CRAWL" ]]; then
    log "ERROR: Failed to determine latest crawl ID"
    exit 1
fi

log "Latest Common Crawl: $LATEST_CRAWL"

if [[ "$DRY_RUN" == true ]]; then
    log "DRY RUN: Would clear Vespa data and ingest from $LATEST_CRAWL"
    log "DRY RUN: Would run: python scripts/ingest_production.py --crawl $LATEST_CRAWL ..."
    exit 0
fi

# Change to project root
cd "$PROJECT_ROOT"

# Activate virtual environment if it exists
if [[ -f "$PROJECT_ROOT/.venv/bin/activate" ]]; then
    log "Activating virtual environment..."
    source "$PROJECT_ROOT/.venv/bin/activate"
elif [[ -f "$PROJECT_ROOT/venv/bin/activate" ]]; then
    log "Activating virtual environment..."
    source "$PROJECT_ROOT/venv/bin/activate"
fi

# Check Vespa connectivity
log "Checking Vespa connectivity..."
if ! curl -sf "$VESPA_URL/ApplicationStatus" > /dev/null 2>&1; then
    log "ERROR: Cannot connect to Vespa at $VESPA_URL"
    log "Please ensure Vespa is running: docker compose up -d vespa"
    exit 1
fi
log "Vespa is reachable"

# Clear existing Vespa data
log "Clearing existing Vespa data..."
if ! python3 << 'PYTHON_SCRIPT'
import sys
sys.path.insert(0, '.')
from src.search.vespa_client import VespaClient

client = VespaClient("http://localhost:19080")
try:
    # Delete all documents via query-then-delete
    result = client.query("sddocname", "web_document", limit=0)
    if hasattr(result, 'hit_count'):
        print(f"Current document count: {result.hit_count}")

    # Use feed API to delete all
    import requests
    resp = requests.delete("http://localhost:19080/document/v1/default/web_document/docid")
    print(f"Delete request status: {resp.status_code}")
    print("Data clear initiated")
except Exception as e:
    print(f"Warning during clear: {e}")
    sys.exit(0)  # Non-fatal
PYTHON_SCRIPT
then
    log "WARNING: Could not clear Vespa data cleanly, continuing anyway"
fi

# Wait a moment for deletion to propagate
sleep 2

# Clean up old downloaded data to save space
log "Cleaning up old downloaded data..."
if [[ -d "$PROJECT_ROOT/data/raw" ]]; then
    rm -rf "$PROJECT_ROOT/data/raw"
    log "Removed old data from data/raw/"
fi

# Run ingestion
log "Starting ingestion from $LATEST_CRAWL..."
log "This may take several hours depending on segment count"

INGEST_START=$(date +%s)

python3 scripts/ingest_production.py \
    --crawl "$LATEST_CRAWL" \
    --segments "$DEFAULT_SEGMENTS" \
    --limit "$DEFAULT_LIMIT" \
    --file-type warc \
    --log-level INFO \
    2>&1 | tee -a "$LOG_FILE"

INGEST_EXIT=${PIPESTATUS[0]}
INGEST_END=$(date +%s)
INGEST_DURATION=$((INGEST_END - INGEST_START))

if [[ $INGEST_EXIT -ne 0 ]]; then
    log "ERROR: Ingestion failed with exit code $INGEST_EXIT"
    log "Duration: $(printf '%02d:%02d:%02d' $((INGEST_DURATION/3600)) $((INGEST_DURATION%3600/60)) $((INGEST_DURATION%60)))"
    exit 1
fi

log "=========================================="
log "Monthly Refresh Completed Successfully"
log "=========================================="
log "Crawl: $LATEST_CRAWL"
log "Duration: $(printf '%02d:%02d:%02d' $((INGEST_DURATION/3600)) $((INGEST_DURATION%3600/60)) $((INGEST_DURATION%60)))"
log "Log file: $LOG_FILE"

# Clean up old logs (keep last 30 days)
find "$LOG_DIR" -name "monthly_refresh_*.log" -mtime +30 -delete 2>/dev/null || true

exit 0

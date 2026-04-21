#!/bin/bash
#
# Vespa Restore Script
#
# Restores Vespa data from a backup archive.
# WARNING: This will OVERWRITE existing data!
#
# Usage:
#   ./scripts/restore_vespa.sh                     # Restore from latest backup
#   ./scripts/restore_vespa.sh /path/to/backup.tar.gz  # Restore specific backup

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

# Configuration
BACKUP_FILE="${1:-$PROJECT_ROOT/backups/latest.tar.gz}"
VESPA_CONTAINER="${VESPA_CONTAINER:-web-snapshot-vespa}"

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

log_info() {
    echo -e "${GREEN}[INFO]${NC} $*"
}

log_warn() {
    echo -e "${YELLOW}[WARN]${NC} $*"
}

log_error() {
    echo -e "${RED}[ERROR]${NC} $*"
}

# Verify backup file exists
if [[ ! -f "$BACKUP_FILE" ]]; then
    log_error "Backup file not found: $BACKUP_FILE"
    exit 1
fi

BACKUP_NAME=$(basename "$BACKUP_FILE")
BACKUP_SIZE=$(du -h "$BACKUP_FILE" | cut -f1)

log_info "Starting Vespa restore..."
log_info "Backup file: $BACKUP_NAME ($BACKUP_SIZE)"

# Warning and confirmation
echo ""
echo -e "${RED}WARNING: This will DESTROY all existing Vespa data!${NC}"
echo "The restore operation will:"
echo "  1. Stop the Vespa container"
echo "  2. Remove all existing data"
echo "  3. Extract the backup archive"
echo "  4. Restart Vespa"
echo ""
read -p "Are you sure you want to continue? (yes/no): " CONFIRM

if [[ "$CONFIRM" != "yes" ]]; then
    log_info "Restore cancelled by user"
    exit 0
fi

# Verify checksum if available
CHECKSUM_FILE="${BACKUP_FILE}.sha256"
if [[ -f "$CHECKSUM_FILE" ]]; then
    log_info "Verifying backup checksum..."
    cd "$(dirname "$BACKUP_FILE")"
    if sha256sum -c "$CHECKSUM_FILE" > /dev/null 2>&1; then
        log_info "Checksum verified ✓"
    else
        log_error "Checksum verification failed!"
        read -p "Continue anyway? (yes/no): " FORCE_CONTINUE
        if [[ "$FORCE_CONTINUE" != "yes" ]]; then
            exit 1
        fi
    fi
else
    log_warn "No checksum file found, skipping verification"
fi

# Check if Vespa container exists
if docker ps -a | grep -q "$VESPA_CONTAINER"; then
    log_info "Stopping Vespa container..."
    docker stop "$VESPA_CONTAINER" || true

    log_info "Removing existing Vespa data volume..."
    docker rm -f "$VESPA_CONTAINER" || true
fi

# Recreate Vespa container with fresh volume
log_info "Recreating Vespa container..."
cd "$PROJECT_ROOT"
docker compose up -d vespa

# Wait for Vespa to be ready
log_info "Waiting for Vespa to start..."
sleep 10

for i in {1..30}; do
    if curl -sf http://localhost:19071/status > /dev/null 2>&1; then
        log_info "Vespa is ready"
        break
    fi
    echo -n "."
    sleep 2
done

if ! curl -sf http://localhost:19071/status > /dev/null 2>&1; then
    log_error "Vespa failed to start"
    exit 1
fi

# Stop Vespa for restore
log_info "Stopping Vespa for restore..."
docker stop "$VESPA_CONTAINER"

# Restore data
log_info "Restoring data from backup..."
docker run --rm \
    -v "${VESPA_CONTAINER}-data:/opt/vespa/var" \
    -v "$(realpath "$BACKUP_FILE"):/backup.tar.gz:ro" \
    alpine:3.19 \
    sh -c 'cd /opt/vespa/var && rm -rf * && tar xzf /backup.tar.gz --strip-components=3'

# Restart Vespa
log_info "Restarting Vespa..."
docker start "$VESPA_CONTAINER"

# Wait for Vespa to be ready
log_info "Waiting for Vespa to be ready..."
for i in {1..60}; do
    if curl -sf http://localhost:19071/status > /dev/null 2>&1; then
        log_info "Vespa is ready!"
        break
    fi
    echo -n "."
    sleep 2
done

# Redeploy schema
log_info "Redeploying Vespa schema..."
python "$PROJECT_ROOT/scripts/deploy_schema.py" || {
    log_warn "Schema deployment had warnings, continuing..."
}

log_info "Restore complete!"
log_info "Verify data with: curl http://localhost:19080/document/v1/default/web_document/docid"

echo ""
echo "========================================"
echo "Restore Summary"
echo "========================================"
echo "Restored from: $BACKUP_NAME"
echo "Size: $BACKUP_SIZE"
echo "Vespa URL: http://localhost:19080"
echo "========================================"

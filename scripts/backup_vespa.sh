#!/bin/bash
#
# Vespa Backup Script
#
# Backs up Vespa data to a tar.gz archive.
# Should be run periodically (daily recommended) and offsite copies made.
#
# Usage:
#   ./scripts/backup_vespa.sh                    # Backup to default location
#   ./scripts/backup_vespa.sh /path/to/backups   # Custom backup directory
#   ./scripts/backup_vespa.sh --s3 bucket/path   # Upload to S3 after backup

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

# Configuration
BACKUP_DIR="${1:-$PROJECT_ROOT/backups}"
VESPA_CONTAINER="${VESPA_CONTAINER:-web-snapshot-vespa}"
RETENTION_DAYS="${RETENTION_DAYS:-30}"
TIMESTAMP=$(date +%Y%m%d_%H%M%S)
BACKUP_NAME="vespa_backup_${TIMESTAMP}.tar.gz"
LOCK_FILE="/tmp/vespa_backup.lock"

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

# Prevent concurrent runs
if [[ -f "$LOCK_FILE" ]]; then
    LOCK_PID=$(cat "$LOCK_FILE" 2>/dev/null || echo "")
    if [[ -n "$LOCK_PID" ]] && kill -0 "$LOCK_PID" 2>/dev/null; then
        log_error "Another backup is already running (PID: $LOCK_PID)"
        exit 1
    fi
fi

echo $$ > "$LOCK_FILE"
trap 'rm -f "$LOCK_FILE"' EXIT

# Create backup directory
mkdir -p "$BACKUP_DIR"

log_info "Starting Vespa backup..."
log_info "Backup directory: $BACKUP_DIR"
log_info "Timestamp: $TIMESTAMP"

# Check if Vespa container is running
if ! docker ps | grep -q "$VESPA_CONTAINER"; then
    log_error "Vespa container '$VESPA_CONTAINER' is not running"
    exit 1
fi

# Flush Vespa data to disk
log_info "Flushing Vespa data to disk..."
docker exec "$VESPA_CONTAINER" vespa-proton-cmd --local triggerFlush || {
    log_warn "Could not trigger flush, continuing anyway"
}

# Wait for flush to complete
sleep 5

# Create backup archive
log_info "Creating backup archive..."
BACKUP_PATH="$BACKUP_DIR/$BACKUP_NAME"

docker exec "$VESPA_CONTAINER" tar czf - /opt/vespa/var > "$BACKUP_PATH" || {
    log_error "Backup failed"
    rm -f "$BACKUP_PATH"
    exit 1
}

BACKUP_SIZE=$(du -h "$BACKUP_PATH" | cut -f1)
log_info "Backup created: $BACKUP_NAME ($BACKUP_SIZE)"

# Create symlink to latest backup
ln -sf "$BACKUP_NAME" "$BACKUP_DIR/latest.tar.gz"
log_info "Updated 'latest.tar.gz' symlink"

# Calculate checksum
cd "$BACKUP_DIR"
sha256sum "$BACKUP_NAME" > "$BACKUP_NAME.sha256"
log_info "Created checksum: $BACKUP_NAME.sha256"

# Cleanup old backups
log_info "Cleaning up backups older than $RETENTION_DAYS days..."
DELETED=$(find "$BACKUP_DIR" -name "vespa_backup_*.tar.gz" -mtime +$RETENTION_DAYS -print -delete | wc -l)
find "$BACKUP_DIR" -name "vespa_backup_*.sha256" -mtime +$RETENTION_DAYS -delete
log_info "Deleted $DELETED old backup(s)"

# Optional S3 upload
if [[ "${S3_BUCKET:-}" != "" ]]; then
    log_info "Uploading to S3: s3://$S3_BUCKET/"
    if command -v aws &> /dev/null; then
        aws s3 cp "$BACKUP_PATH" "s3://$S3_BUCKET/vespa-backups/"
        aws s3 cp "$BACKUP_PATH.sha256" "s3://$S3_BUCKET/vespa-backups/"
        log_info "S3 upload complete"
    else
        log_warn "AWS CLI not found, skipping S3 upload"
    fi
fi

log_info "Backup complete!"
log_info "Location: $BACKUP_PATH"
log_info "Size: $BACKUP_SIZE"

# Print summary
echo ""
echo "========================================"
echo "Backup Summary"
echo "========================================"
echo "File: $BACKUP_NAME"
echo "Size: $BACKUP_SIZE"
echo "Location: $BACKUP_PATH"
echo "Checksum: $(cat "$BACKUP_PATH.sha256" | cut -d' ' -f1)"
[[ "${S3_BUCKET:-}" != "" ]] && echo "S3: s3://$S3_BUCKET/vespa-backups/"
echo "========================================"

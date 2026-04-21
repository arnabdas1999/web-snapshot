#!/bin/bash
#
# Setup cron job for monthly Common Crawl refresh
#
# This script adds a cron entry that runs monthly_refresh.sh
# on the 5th of each month at 2:00 AM (Common Crawl releases
# are typically mid-month, so this gives buffer time).
#
# Usage:
#   ./scripts/setup_cron.sh              # Install cron job
#   ./scripts/setup_cron.sh --remove     # Remove cron job
#   ./scripts/setup_cron.sh --show       # Show current cron jobs

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
REFRESH_SCRIPT="$PROJECT_ROOT/scripts/monthly_refresh.sh"
LOG_DIR="$PROJECT_ROOT/logs"

# Cron schedule: 2:00 AM on the 5th of each month
# Common Crawl typically releases mid-month, so running on the 5th
# ensures we catch the previous month's release
CRON_SCHEDULE="0 2 5 * *"

# Marker comment to identify our cron job
CRON_MARKER="# web_snapshot_monthly_refresh"

show_usage() {
    cat << EOF
Usage: $0 [OPTION]

Options:
    --install    Install the monthly refresh cron job (default)
    --remove     Remove the monthly refresh cron job
    --show       Show current cron jobs for this user
    --help       Show this help message

Environment Variables:
    SEGMENTS     Number of segments to ingest (default: 100)
    LIMIT        Maximum documents to index (default: 50000)
    VESPA_URL    Vespa endpoint URL (default: http://localhost:19080)

The cron job will run at 2:00 AM on the 5th of each month.
Logs are saved to: $LOG_DIR/

Examples:
    $0                           # Install with defaults
    SEGMENTS=50 LIMIT=10000 $0   # Install with custom limits
    $0 --remove                  # Remove the cron job
    $0 --show                    # View current cron jobs
EOF
}

# Check if refresh script exists
if [[ ! -f "$REFRESH_SCRIPT" ]]; then
    echo "ERROR: Refresh script not found: $REFRESH_SCRIPT"
    exit 1
fi

# Ensure refresh script is executable
if [[ ! -x "$REFRESH_SCRIPT" ]]; then
    chmod +x "$REFRESH_SCRIPT"
    echo "Made refresh script executable"
fi

# Create log directory
mkdir -p "$LOG_DIR"

# Build environment variable exports for cron
ENV_VARS=""
[[ -n "${SEGMENTS:-}" ]] && ENV_VARS="${ENV_VARS}SEGMENTS=$SEGMENTS "
[[ -n "${LIMIT:-}" ]] && ENV_VARS="${ENV_VARS}LIMIT=$LIMIT "
[[ -n "${VESPA_URL:-}" ]] && ENV_VARS="${ENV_VARS}VESPA_URL=$VESPA_URL "

# Build the cron command
if [[ -n "$ENV_VARS" ]]; then
    CRON_COMMAND="$CRON_SCHEDULE $ENV_VARS$REFRESH_SCRIPT >> $LOG_DIR/cron.log 2>&1 $CRON_MARKER"
else
    CRON_COMMAND="$CRON_SCHEDULE $REFRESH_SCRIPT >> $LOG_DIR/cron.log 2>&1 $CRON_MARKER"
fi

install_cron() {
    echo "Installing monthly refresh cron job..."

    # Get current crontab
    CURRENT_CRONTAB=$(crontab -l 2>/dev/null || echo "")

    # Check if already installed
    if echo "$CURRENT_CRONTAB" | grep -q "$CRON_MARKER"; then
        echo "Cron job already exists. Updating..."
        # Remove old entry
        CURRENT_CRONTAB=$(echo "$CURRENT_CRONTAB" | grep -v "$CRON_MARKER")
    fi

    # Add new entry
    NEW_CRONTAB="$CURRENT_CRONTAB
$CRON_COMMAND"

    # Install new crontab
    echo "$NEW_CRONTAB" | crontab -

    echo "✓ Cron job installed successfully"
    echo ""
    echo "Schedule: 2:00 AM on the 5th of each month"
    echo "Script: $REFRESH_SCRIPT"
    [[ -n "$ENV_VARS" ]] && echo "Environment: $ENV_VARS"
    echo "Logs: $LOG_DIR/cron.log"
    echo ""
    echo "To verify, run: crontab -l"
}

remove_cron() {
    echo "Removing monthly refresh cron job..."

    # Get current crontab
    CURRENT_CRONTAB=$(crontab -l 2>/dev/null || echo "")

    # Check if installed
    if ! echo "$CURRENT_CRONTAB" | grep -q "$CRON_MARKER"; then
        echo "Cron job not found (already removed?)"
        return 0
    fi

    # Remove entry
    NEW_CRONTAB=$(echo "$CURRENT_CRONTAB" | grep -v "$CRON_MARKER")

    # Install new crontab (or empty if nothing left)
    echo "$NEW_CRONTAB" | crontab -

    echo "✓ Cron job removed successfully"
}

show_cron() {
    echo "Current cron jobs for user $USER:"
    echo "=========================================="
    crontab -l 2>/dev/null || echo "(no crontab for $USER)"
    echo "=========================================="

    # Highlight our job if present
    if crontab -l 2>/dev/null | grep -q "$CRON_MARKER"; then
        echo ""
        echo "Web Snapshot monthly refresh job:"
        crontab -l | grep "$CRON_MARKER"
    fi
}

# Main
COMMAND="${1:---install}"

case "$COMMAND" in
    --install|-i|install)
        install_cron
        ;;
    --remove|-r|remove)
        remove_cron
        ;;
    --show|-s|show)
        show_cron
        ;;
    --help|-h|help)
        show_usage
        ;;
    *)
        echo "ERROR: Unknown option: $COMMAND"
        show_usage
        exit 1
        ;;
esac

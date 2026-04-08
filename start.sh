#!/bin/bash
# Quick Start Script for Offline Web Snapshot
# Run from the web-snapshot directory

set -e

echo "🚀 Starting Offline Web Snapshot..."
echo ""

# Colors
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
NC='\033[0m' # No Color

# Check OrbStack/Docker
if ! command -v docker &> /dev/null; then
    echo -e "${RED}Error: Docker not found. Please install OrbStack or Docker Desktop.${NC}"
    exit 1
fi

echo -e "${GREEN}✓${NC} Docker found"

# Parse arguments
ACTION=${1:-"start"}

case $ACTION in
    start)
        echo ""
        echo "Starting services..."

        # Start Vespa
        echo "  Starting Vespa (this may take a minute)..."
        docker compose up -d vespa

        # Wait for Vespa to be ready
        echo "  Waiting for Vespa to be ready..."
        for i in {1..60}; do
            if curl -s http://localhost:19071/status > /dev/null 2>&1; then
                echo -e "${GREEN}  ✓${NC} Vespa is ready"
                break
            fi
            if [ $i -eq 60 ]; then
                echo -e "${RED}  ✗${NC} Vespa failed to start. Check logs: docker compose logs vespa"
                exit 1
            fi
            sleep 2
        done

        # Deploy schema
        echo "  Deploying Vespa schema..."
        python3 scripts/deploy_schema.py --url http://localhost

        # Start API
        echo "  Starting Search API..."
        docker compose up -d api

        # Wait for API
        echo "  Waiting for API..."
        for i in {1..30}; do
            if curl -s http://localhost:8080/health > /dev/null 2>&1; then
                echo -e "${GREEN}  ✓${NC} API is ready"
                break
            fi
            sleep 1
        done

        echo ""
        echo -e "${GREEN}✅ Services started successfully!${NC}"
        echo ""
        echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
        echo ""
        echo "  🌐 Web UI:     http://localhost:8080"
        echo "  🔍 Search API: http://localhost:8080/search?q=test"
        echo "  📊 Vespa:      http://localhost:19071"
        echo ""
        echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
        echo ""
        echo "To index documents, run:"
        echo "  python3 -m src.ingestion.download --crawl CC-MAIN-2024-10 --segments 1"
        echo ""
        ;;

    stop)
        echo "Stopping services..."
        docker compose down
        echo -e "${GREEN}✓${NC} Services stopped"
        ;;

    logs)
        docker compose logs -f ${2:-api}
        ;;

    status)
        echo "Service Status:"
        echo ""
        docker compose ps
        echo ""

        if curl -s http://localhost:8080/health > /dev/null 2>&1; then
            echo -e "API:    ${GREEN}Healthy${NC}"
        else
            echo -e "API:    ${RED}Not responding${NC}"
        fi

        if curl -s http://localhost:19071/status > /dev/null 2>&1; then
            echo -e "Vespa:  ${GREEN}Healthy${NC}"
        else
            echo -e "Vespa:  ${RED}Not responding${NC}"
        fi
        ;;

    demo)
        echo "Loading demo data..."
        python3 -c "
from src.search.vespa_client import VespaClient
import time

client = VespaClient('http://localhost:19080')

# Sample documents
docs = [
    {'url': 'https://example.com/ml-guide', 'title': 'Machine Learning Guide', 'content': 'A comprehensive guide to machine learning algorithms, neural networks, and deep learning. Learn about supervised and unsupervised learning techniques.', 'domain': 'example.com'},
    {'url': 'https://example.com/python-async', 'title': 'Python Async Programming', 'content': 'Learn how to use async/await in Python. This guide covers asyncio, coroutines, and concurrent programming patterns.', 'domain': 'example.com'},
    {'url': 'https://example.com/web-scraping', 'title': 'Web Scraping with Python', 'content': 'Extract data from websites using Python. Covers BeautifulSoup, Scrapy, and handling JavaScript-rendered pages.', 'domain': 'example.com'},
    {'url': 'https://example.com/docker-basics', 'title': 'Docker Fundamentals', 'content': 'Introduction to Docker containers. Learn about images, containers, Dockerfiles, and container orchestration.', 'domain': 'example.com'},
    {'url': 'https://example.com/api-design', 'title': 'REST API Design Best Practices', 'content': 'Design robust and scalable REST APIs. Topics include resource naming, versioning, authentication, and rate limiting.', 'domain': 'example.com'},
]

for i, doc in enumerate(docs):
    doc['crawl_date'] = int(time.time())
    doc['content_length'] = len(doc['content'])
    if client.index_document(doc):
        print(f'Indexed: {doc[\"title\"]}')
    else:
        print(f'Failed: {doc[\"title\"]}')

print('Demo data loaded!')
"
        echo ""
        echo -e "${GREEN}✓${NC} Demo data loaded. Search at http://localhost:8080"
        ;;

    *)
        echo "Usage: $0 {start|stop|logs|status|demo}"
        echo ""
        echo "Commands:"
        echo "  start   - Start all services"
        echo "  stop    - Stop all services"
        echo "  logs    - Show logs (optional: specify service name)"
        echo "  status  - Check service status"
        echo "  demo    - Load demo data for testing"
        exit 1
        ;;
esac

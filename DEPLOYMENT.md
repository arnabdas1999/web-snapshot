# Production Deployment Guide

This guide covers deploying the Offline Web Snapshot service in production environments.

## Table of Contents

- [Prerequisites](#prerequisites)
- [Quick Start](#quick-start)
- [Production Configuration](#production-configuration)
- [Security](#security)
- [Monitoring](#monitoring)
- [Backup & Recovery](#backup--recovery)
- [Scaling](#scaling)
- [Troubleshooting](#troubleshooting)

---

## Prerequisites

### Minimum Requirements

| Component | CPU | Memory | Storage |
|-----------|-----|--------|---------|
| Vespa | 4 cores | 8 GB | 100 GB SSD |
| API | 2 cores | 2 GB | 10 GB |
| Ingestion | 4 cores | 4 GB | 50 GB (temp) |

### Recommended for Production

| Component | CPU | Memory | Storage |
|-----------|-----|--------|---------|
| Vespa | 8+ cores | 32 GB | 500 GB+ NVMe SSD |
| API | 4 cores | 4 GB | 20 GB |
| Ingestion | 8 cores | 8 GB | 100 GB (temp) |

### Software Requirements

- Docker 24.0+ and Docker Compose 2.20+
- Python 3.11+ (for local ingestion scripts)
- curl, jq (for health checks and scripting)

---

## Quick Start

### 1. Clone and Prepare

```bash
git clone <repo-url> web-snapshot
cd web-snapshot

# Copy environment template
cp .env.example .env
# Edit .env with your production values
```

### 2. Start Core Services

```bash
# Start Vespa and API
docker compose up -d vespa api

# Wait for Vespa to be ready (takes 1-2 minutes)
./scripts/wait_for_vespa.sh

# Deploy the schema
python scripts/deploy_schema.py
```

### 3. Configure Authentication

```bash
# Generate API keys
export WEB_SNAPSHOT_API_KEYS="$(openssl rand -hex 32)"
export WEB_SNAPSHOT_ADMIN_API_KEYS="$(openssl rand -hex 32)"

# Add to .env file
echo "WEB_SNAPSHOT_API_KEYS=$WEB_SNAPSHOT_API_KEYS" >> .env
echo "WEB_SNAPSHOT_ADMIN_API_KEYS=$WEB_SNAPSHOT_ADMIN_API_KEYS" >> .env

# Restart API to pick up new keys
docker compose restart api
```

### 4. Run Initial Ingestion

```bash
# Ingest sample data (1000 documents)
docker compose --profile ingestion run --rm ingestion \
  --segments 5 --limit 1000
```

### 5. Verify Installation

```bash
# Health check
curl http://localhost:8080/health

# Test search
curl "http://localhost:8080/search?q=python" \
  -H "X-API-Key: $WEB_SNAPSHOT_API_KEYS"

# Check Vespa stats
curl http://localhost:8080/stats
```

---

## Production Configuration

### Environment Variables

Create a `.env` file with production settings:

```env
# Environment
ENVIRONMENT=production

# Vespa
VESPA_URL=http://vespa:8080

# Security (REQUIRED for production)
WEB_SNAPSHOT_API_KEYS=your-api-key-here
WEB_SNAPSHOT_ADMIN_API_KEYS=your-admin-key-here
DISABLE_AUTH=false

# CORS (adjust for your domain)
CORS_ORIGINS=https://search.yourcompany.com,https://admin.yourcompany.com

# Rate Limiting
RATE_LIMIT_DEFAULT=100/minute
RATE_LIMIT_SEARCH=60/minute

# Logging
LOG_LEVEL=INFO

# Ingestion settings
SEGMENTS=100
LIMIT=50000
```

### Docker Compose Overrides

Create `docker-compose.prod.yml` for production-specific settings:

```yaml
version: '3.8'

services:
  vespa:
    deploy:
      resources:
        limits:
          cpus: '8'
          memory: 32G
    volumes:
      - vespa-data:/opt/vespa/var
      - ./backups:/backups:ro

  api:
    deploy:
      replicas: 2
      resources:
        limits:
          cpus: '2'
          memory: 2G
    restart: unless-stopped

  ingestion:
    deploy:
      resources:
        limits:
          cpus: '4'
          memory: 8G
```

Deploy with:

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d
```

---

## Security

### API Key Management

1. **Generate strong keys**:
   ```bash
   openssl rand -hex 32
   ```

2. **Rotate keys regularly**:
   ```bash
   # Add new key
   WEB_SNAPSHOT_API_KEYS="old-key,new-key"

   # Update services
   docker compose up -d

   # Remove old key after clients migrate
   WEB_SNAPSHOT_API_KEYS="new-key"
   ```

3. **Use separate keys for different clients**:
   ```bash
   WEB_SNAPSHOT_API_KEYS="mobile-app-key,web-app-key,internal-key"
   ```

### Network Security

1. **Run behind a reverse proxy** (nginx/traefik) with TLS
2. **Restrict Vespa ports** to internal network only
3. **Use Docker networks** for service isolation

Example nginx config:

```nginx
server {
    listen 443 ssl http2;
    server_name search.yourcompany.com;

    ssl_certificate /etc/ssl/certs/yourcert.crt;
    ssl_certificate_key /etc/ssl/private/yourkey.key;

    location / {
        proxy_pass http://localhost:8080;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
    }
}
```

---

## Monitoring

### Health Checks

Built-in endpoints:
- `GET /health` - Service health
- `GET /ready` - Readiness probe
- `GET /metrics` - Prometheus metrics

### Key Metrics

Monitor these Prometheus metrics:

```prometheus
# Request rate
rate(web_snapshot_requests_total[5m])

# Error rate
rate(web_snapshot_errors_total[5m])

# Search latency
histogram_quantile(0.95, rate(web_snapshot_search_duration_seconds_bucket[5m]))

# Vespa document count
web_snapshot_vespa_documents_total
```

### Alerting Rules

Example Prometheus alerts:

```yaml
groups:
  - name: web_snapshot
    rules:
      - alert: VespaDown
        expr: up{job="vespa"} == 0
        for: 1m
        annotations:
          summary: "Vespa is down"

      - alert: HighErrorRate
        expr: rate(web_snapshot_errors_total[5m]) > 0.1
        for: 5m
        annotations:
          summary: "High error rate detected"

      - alert: LowDiskSpace
        expr: node_filesystem_avail_bytes{mountpoint="/"} / node_filesystem_size_bytes{mountpoint="/"} < 0.1
        for: 5m
        annotations:
          summary: "Low disk space (< 10%)"
```

---

## Backup & Recovery

### Automated Backups

Set up daily backups with cron:

```bash
# Install backup cron job (runs daily at 2 AM)
echo "0 2 * * * $(pwd)/scripts/backup_vespa.sh $(pwd)/backups" | crontab -
```

Configure S3 upload:

```bash
export S3_BUCKET=mycompany-backups
export AWS_ACCESS_KEY_ID=...
export AWS_SECRET_ACCESS_KEY=...

# Add to crontab with S3
(crontab -l 2>/dev/null; echo "S3_BUCKET=$S3_BUCKET AWS_ACCESS_KEY_ID=$AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY=$AWS_SECRET_ACCESS_KEY 0 2 * * * $(pwd)/scripts/backup_vespa.sh $(pwd)/backups") | crontab -
```

### Manual Backup

```bash
./scripts/backup_vespa.sh /path/to/backup/dir
```

### Restore from Backup

```bash
# Restore from latest backup
./scripts/restore_vespa.sh

# Restore specific backup
./scripts/restore_vespa.sh /path/to/backup/vespa_backup_20240421_120000.tar.gz
```

**⚠️ Warning**: Restore will overwrite all existing data!

---

## Scaling

### Horizontal Scaling (Vespa Cluster)

For larger deployments, run Vespa as a multi-node cluster:

```yaml
# docker-compose.cluster.yml
version: '3.8'

services:
  vespa-config:
    image: vespaengine/vespa:latest
    command: configserver
    # ...

  vespa-admin:
    image: vespaengine/vespa:latest
    command: services
    # ...

  vespa-node-1:
    image: vespaengine/vespa:latest
    command: services
    # ...

  vespa-node-2:
    image: vespaengine/vespa:latest
    command: services
    # ...
```

See [Vespa documentation](https://docs.vespa.ai/) for cluster setup details.

### API Scaling

Scale the API horizontally:

```bash
docker compose up -d --scale api=3
```

Use a load balancer in front of the API containers.

---

## Monthly Data Refresh

Enable automatic monthly refresh to stay current with Common Crawl:

```bash
# Install cron job (runs on 5th of each month)
./scripts/setup_cron.sh

# Or customize
SEGMENTS=200 LIMIT=100000 ./scripts/setup_cron.sh

# Verify
./scripts/setup_cron.sh --show
```

---

## Troubleshooting

### Vespa Won't Start

```bash
# Check logs
docker logs web-snapshot-vespa

# Check memory
docker stats web-snapshot-vespa

# Increase memory limit
docker compose up -d --no-deps vespa
```

### Ingestion Fails

```bash
# Check disk space
df -h

# Resume from checkpoint
./scripts/ingest_production.py --resume --job-id <job-id>

# Clear checkpoints and restart
rm -rf data/checkpoints/*
```

### API Errors

```bash
# Check API logs
docker logs web-snapshot-api

# Test Vespa connectivity
curl http://localhost:19080/ApplicationStatus

# Restart API
docker compose restart api
```

### Performance Issues

1. **Slow searches**: Increase Vespa memory, optimize ranking profile
2. **Ingestion slow**: Increase segment count, use more workers
3. **High latency**: Check disk I/O, upgrade to NVMe SSD

---

## Support

- **Issues**: [GitHub Issues](https://github.com/yourorg/web-snapshot/issues)
- **Documentation**: [README.md](README.md)
- **Vespa Docs**: https://docs.vespa.ai/

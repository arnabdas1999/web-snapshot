#!/usr/bin/env python
"""
Deploy Vespa schema and configuration.

Usage:
    python scripts/deploy_schema.py [--url VESPA_URL]
"""

import argparse
import logging
import subprocess
import sys
import time
from pathlib import Path

logger = logging.getLogger(__name__)


def wait_for_vespa(timeout: int = 300) -> bool:
    """Wait for Vespa to be ready."""
    import requests

    logger.info("Waiting for Vespa...")
    start = time.time()

    while time.time() - start < timeout:
        try:
            response = requests.get("http://localhost:19071/status", timeout=5)
            if response.status_code == 200:
                logger.info("Vespa is ready")
                return True
        except requests.RequestException:
            pass
        time.sleep(5)

    logger.error(f"Vespa not ready after {timeout}s")
    return False


def deploy_application(app_dir: Path) -> bool:
    """Deploy application package to Vespa using docker exec."""
    logger.info(f"Deploying application from {app_dir}")

    try:
        # Use /tmp which is always writable
        container_config_dir = "/tmp/vespa-config"

        # Clean up any previous deployment
        subprocess.run(
            ["docker", "exec", "web-snapshot-vespa", "rm", "-rf", container_config_dir],
            capture_output=True
        )

        # Create app directory in container
        subprocess.run(
            ["docker", "exec", "web-snapshot-vespa", "mkdir", "-p", container_config_dir],
            check=True
        )

        # Copy files to container
        subprocess.run(
            ["docker", "cp", str(app_dir) + "/.", f"web-snapshot-vespa:{container_config_dir}/"],
            check=True
        )

        # Deploy using vespa-deploy
        result = subprocess.run(
            ["docker", "exec", "web-snapshot-vespa", "vespa-deploy", "upload", container_config_dir],
            capture_output=True,
            text=True
        )

        if result.returncode != 0:
            logger.error(f"Upload failed: {result.stderr}")
            return False

        logger.info(f"Upload successful: {result.stdout.strip()}")

        # Prepare
        result = subprocess.run(
            ["docker", "exec", "web-snapshot-vespa", "vespa-deploy", "prepare"],
            capture_output=True,
            text=True
        )

        if result.returncode != 0:
            logger.error(f"Prepare failed: {result.stderr}")
            return False

        logger.info(f"Prepare successful: {result.stdout.strip()}")

        # Activate
        result = subprocess.run(
            ["docker", "exec", "web-snapshot-vespa", "vespa-deploy", "activate"],
            capture_output=True,
            text=True
        )

        if result.returncode != 0:
            logger.error(f"Activate failed: {result.stderr}")
            return False

        logger.info(f"Activation successful: {result.stdout.strip()}")

        # Wait for activation
        time.sleep(5)

        return True

    except subprocess.CalledProcessError as e:
        logger.error(f"Deployment failed: {e}")
        return False


def verify_deployment() -> bool:
    """Verify the deployment is active."""
    import requests

    try:
        # Check if search endpoint is available
        response = requests.get("http://localhost:19080/ApplicationStatus", timeout=10)
        if response.status_code == 200:
            logger.info("Deployment verified - search endpoint is active")
            return True
    except requests.RequestException:
        pass

    logger.warning("Search endpoint not yet available, but deployment succeeded")
    return True


def main():
    parser = argparse.ArgumentParser(description="Deploy Vespa schema")
    parser.add_argument(
        "--url",
        default="http://localhost",
        help="Vespa URL (default: http://localhost)"
    )
    parser.add_argument(
        "--config-dir",
        default="config/vespa",
        help="Vespa configuration directory"
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=300,
        help="Timeout for waiting for Vespa (seconds)"
    )

    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(levelname)s - %(message)s"
    )

    config_dir = Path(args.config_dir)
    if not config_dir.exists():
        logger.error(f"Config directory not found: {config_dir}")
        sys.exit(1)

    # Wait for Vespa
    if not wait_for_vespa(args.timeout):
        sys.exit(1)

    # Deploy
    if not deploy_application(config_dir):
        sys.exit(1)

    # Verify
    verify_deployment()

    logger.info("Schema deployment complete!")
    logger.info("Search API available at: http://localhost:19080")


if __name__ == "__main__":
    main()

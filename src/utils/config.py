"""Configuration utilities for the web snapshot service."""

import os
from pathlib import Path
from typing import Any, Optional
from dataclasses import dataclass, field

import yaml


@dataclass
class ServiceConfig:
    """Main service configuration."""
    vespa_url: str = "http://localhost:8080"
    data_dir: str = "data"
    log_level: str = "INFO"

    @classmethod
    def from_env(cls) -> 'ServiceConfig':
        """Load configuration from environment variables."""
        return cls(
            vespa_url=os.getenv('VESPA_URL', 'http://localhost:8080'),
            data_dir=os.getenv('DATA_DIR', 'data'),
            log_level=os.getenv('LOG_LEVEL', 'INFO')
        )


def load_yaml_config(path: str) -> dict:
    """Load a YAML configuration file."""
    with open(path, 'r') as f:
        return yaml.safe_load(f)


def get_project_root() -> Path:
    """Get the project root directory."""
    return Path(__file__).parent.parent.parent

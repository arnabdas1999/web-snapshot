"""Configuration utilities for the web snapshot service."""

import os
import re
from pathlib import Path
from typing import Any, Optional
from dataclasses import dataclass, field

import yaml


def expand_env_vars(value: Any) -> Any:
    """
    Recursively expand environment variables in configuration values.

    Supports ${VAR_NAME} and ${VAR_NAME:default} syntax.
    """
    if isinstance(value, str):
        # Match ${VAR_NAME} or ${VAR_NAME:default}
        pattern = r'\$\{([^}:]+)(?::([^}]*))?\}'

        def replacer(match):
            var_name = match.group(1)
            default = match.group(2)
            env_value = os.getenv(var_name)

            if env_value is not None:
                return env_value
            if default is not None:
                return default
            return match.group(0)  # Keep original if no value/default

        return re.sub(pattern, replacer, value)

    elif isinstance(value, dict):
        return {k: expand_env_vars(v) for k, v in value.items()}

    elif isinstance(value, list):
        return [expand_env_vars(item) for item in value]

    return value


@dataclass
class ServiceConfig:
    """Main service configuration."""
    vespa_url: str = "http://localhost:8080"
    data_dir: str = "data"
    log_level: str = "INFO"
    environment: str = "development"

    @classmethod
    def from_env(cls) -> 'ServiceConfig':
        """Load configuration from environment variables."""
        return cls(
            vespa_url=os.getenv('VESPA_URL', 'http://localhost:8080'),
            data_dir=os.getenv('DATA_DIR', 'data'),
            log_level=os.getenv('LOG_LEVEL', 'INFO'),
            environment=os.getenv('ENVIRONMENT', 'development')
        )


@dataclass
class EnvironmentConfig:
    """
    Complete environment-specific configuration.

    Loads from environment-specific YAML files and supports
    environment variable overrides.
    """
    environment: str = "development"
    api: dict = field(default_factory=lambda: {})
    vespa: dict = field(default_factory=lambda: {})
    security: dict = field(default_factory=lambda: {})
    rate_limits: dict = field(default_factory=lambda: {})
    logging: dict = field(default_factory=lambda: {})
    curation: dict = field(default_factory=lambda: {})
    ingestion: dict = field(default_factory=lambda: {})
    data: dict = field(default_factory=lambda: {})
    tls: dict = field(default_factory=lambda: {})
    monitoring: dict = field(default_factory=lambda: {})

    @classmethod
    def load(cls, environment: Optional[str] = None) -> 'EnvironmentConfig':
        """
        Load configuration for the specified environment.

        Args:
            environment: Environment name (development, staging, production).
                        If not provided, uses ENVIRONMENT env var or 'development'.

        Returns:
            EnvironmentConfig instance
        """
        env = environment or os.getenv('ENVIRONMENT', 'development')

        # Look for config file
        config_paths = [
            Path(f"config/environments/{env}.yaml"),
            Path(f"config/{env}.yaml"),
            Path("config/curation.yaml").parent / f"{env}.yaml",
        ]

        config_data = {}
        for config_path in config_paths:
            if config_path.exists():
                with open(config_path, 'r') as f:
                    config_data = yaml.safe_load(f) or {}
                break

        # Expand environment variables in config
        config_data = expand_env_vars(config_data)

        return cls(
            environment=config_data.get('environment', env),
            api=config_data.get('api', {}),
            vespa=config_data.get('vespa', {}),
            security=config_data.get('security', {}),
            rate_limits=config_data.get('rate_limits', {}),
            logging=config_data.get('logging', {}),
            curation=config_data.get('curation', {}),
            ingestion=config_data.get('ingestion', {}),
            data=config_data.get('data', {}),
            tls=config_data.get('tls', {}),
            monitoring=config_data.get('monitoring', {}),
        )

    def get(self, section: str, key: str, default: Any = None) -> Any:
        """Get a configuration value from a section."""
        section_dict = getattr(self, section, {})
        return section_dict.get(key, default)

    @property
    def vespa_url(self) -> str:
        """Get Vespa URL."""
        return self.vespa.get('url', os.getenv('VESPA_URL', 'http://localhost:19080'))

    @property
    def is_production(self) -> bool:
        """Check if running in production."""
        return self.environment == 'production'

    @property
    def auth_enabled(self) -> bool:
        """Check if authentication is enabled."""
        return self.security.get('auth_enabled', True)

    @property
    def cors_origins(self) -> list[str]:
        """Get CORS origins."""
        origins = self.security.get('cors_origins', [])
        if isinstance(origins, str):
            return [o.strip() for o in origins.split(',')]
        return origins


def load_yaml_config(path: str) -> dict:
    """Load a YAML configuration file with environment variable expansion."""
    with open(path, 'r') as f:
        config = yaml.safe_load(f)
    return expand_env_vars(config)


def get_project_root() -> Path:
    """Get the project root directory."""
    return Path(__file__).parent.parent.parent


# Global config instance (lazy loaded)
_config: Optional[EnvironmentConfig] = None


def get_config() -> EnvironmentConfig:
    """Get the global configuration instance."""
    global _config
    if _config is None:
        _config = EnvironmentConfig.load()
    return _config


def reload_config() -> EnvironmentConfig:
    """Reload configuration from files."""
    global _config
    _config = EnvironmentConfig.load()
    return _config

"""
TLS/HTTPS Configuration for the Web Snapshot API.

Provides SSL context configuration and certificate management
for production deployments.
"""

import os
import ssl
import logging
from pathlib import Path
from typing import Optional, Tuple

logger = logging.getLogger(__name__)


class TLSConfig:
    """
    TLS configuration for HTTPS endpoints.

    Supports certificate files, Let's Encrypt, and self-signed certificates
    for development/testing.
    """

    def __init__(
        self,
        enabled: bool = False,
        cert_file: Optional[str] = None,
        key_file: Optional[str] = None,
        ca_file: Optional[str] = None,
        client_auth_required: bool = False,
        protocols: Optional[list[str]] = None,
        cipher_suites: Optional[list[str]] = None,
        hsts_max_age: int = 31536000,  # 1 year
    ):
        """
        Initialize TLS configuration.

        Args:
            enabled: Whether TLS is enabled
            cert_file: Path to certificate file (PEM format)
            key_file: Path to private key file (PEM format)
            ca_file: Path to CA certificate for client verification
            client_auth_required: Require client certificate authentication
            protocols: Allowed TLS protocol versions
            cipher_suites: Allowed cipher suites
            hsts_max_age: HSTS max-age directive
        """
        self.enabled = enabled
        self.cert_file = cert_file
        self.key_file = key_file
        self.ca_file = ca_file
        self.client_auth_required = client_auth_required
        self.protocols = protocols or ["TLSv1.2", "TLSv1.3"]
        self.cipher_suites = cipher_suites or self._default_cipher_suites()
        self.hsts_max_age = hsts_max_age

    @classmethod
    def from_env(cls) -> 'TLSConfig':
        """Load TLS configuration from environment variables."""
        enabled = os.getenv("TLS_ENABLED", "").lower() in ("true", "1", "yes")

        return cls(
            enabled=enabled,
            cert_file=os.getenv("TLS_CERT_FILE"),
            key_file=os.getenv("TLS_KEY_FILE"),
            ca_file=os.getenv("TLS_CA_FILE"),
            client_auth_required=os.getenv("TLS_CLIENT_AUTH", "").lower() == "required",
            protocols=os.getenv("TLS_PROTOCOLS", "TLSv1.2,TLSv1.3").split(",") if os.getenv("TLS_PROTOCOLS") else None,
            hsts_max_age=int(os.getenv("TLS_HSTS_MAX_AGE", "31536000")),
        )

    def _default_cipher_suites(self) -> list[str]:
        """Return default secure cipher suites."""
        return [
            "ECDHE-ECDSA-AES256-GCM-SHA384",
            "ECDHE-RSA-AES256-GCM-SHA384",
            "ECDHE-ECDSA-CHACHA20-POLY1305",
            "ECDHE-RSA-CHACHA20-POLY1305",
            "ECDHE-ECDSA-AES128-GCM-SHA256",
            "ECDHE-RSA-AES128-GCM-SHA256",
            "ECDHE-ECDSA-AES256-SHA384",
            "ECDHE-RSA-AES256-SHA384",
            "ECDHE-ECDSA-AES128-SHA256",
            "ECDHE-RSA-AES128-SHA256",
        ]

    def validate(self) -> Tuple[bool, str]:
        """
        Validate TLS configuration.

        Returns:
            Tuple of (is_valid, error_message)
        """
        if not self.enabled:
            return True, ""

        # Check certificate file exists
        if self.cert_file:
            if not Path(self.cert_file).exists():
                return False, f"Certificate file not found: {self.cert_file}"
        else:
            return False, "TLS enabled but no certificate file specified (TLS_CERT_FILE)"

        # Check key file exists
        if self.key_file:
            if not Path(self.key_file).exists():
                return False, f"Key file not found: {self.key_file}"
        else:
            return False, "TLS enabled but no key file specified (TLS_KEY_FILE)"

        # Check CA file if client auth required
        if self.client_auth_required and self.ca_file:
            if not Path(self.ca_file).exists():
                return False, f"CA file not found: {self.ca_file}"

        return True, ""

    def create_ssl_context(self) -> Optional[ssl.SSLContext]:
        """
        Create an SSL context from the configuration.

        Returns:
            SSLContext instance or None if TLS not enabled
        """
        if not self.enabled:
            return None

        # Create SSL context
        context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)

        # Load certificate and key
        if self.cert_file and self.key_file:
            context.load_cert_chain(
                certfile=self.cert_file,
                keyfile=self.key_file
            )

        # Load CA certificates for client verification
        if self.ca_file:
            context.load_verify_locations(self.ca_file)

        if self.client_auth_required:
            context.verify_mode = ssl.CERT_REQUIRED

        # Set minimum TLS version
        context.minimum_version = ssl.TLSVersion.TLSv1_2

        # Set cipher suites
        if self.cipher_suites:
            # Note: SSLContext.set_ciphers takes a colon-separated string
            context.set_ciphers(":".join(self.cipher_suites))

        return context

    def get_uvicorn_config(self) -> dict:
        """
        Get Uvicorn configuration for TLS.

        Returns:
            Dictionary with SSL configuration for Uvicorn
        """
        config = {}

        ssl_context = self.create_ssl_context()
        if ssl_context:
            config["ssl_version"] = ssl.PROTOCOL_TLS_SERVER
            config["certfile"] = self.cert_file
            config["keyfile"] = self.key_file

            if self.ca_file and self.client_auth_required:
                config["ca_certs"] = self.ca_file
                config["cert_reqs"] = ssl.CERT_REQUIRED

        return config

    @property
    def hsts_header(self) -> str:
        """Get the Strict-Transport-Security header value."""
        return f"max-age={self.hsts_max_age}; includeSubDomains"


class SelfSignedCertGenerator:
    """
    Generate self-signed certificates for development/testing.

    WARNING: These certificates should NOT be used in production!
    """

    @staticmethod
    def generate(
        hostname: str = "localhost",
        output_dir: Optional[str] = None,
        key_size: int = 2048,
        days_valid: int = 365
    ) -> Tuple[str, str]:
        """
        Generate a self-signed certificate.

        Args:
            hostname: Hostname for the certificate
            output_dir: Directory to save files (default: current dir)
            key_size: RSA key size
            days_valid: Days until expiration

        Returns:
            Tuple of (cert_path, key_path)
        """
        try:
            from cryptography import x509
            from cryptography.x509.oid import NameOID
            from cryptography.hazmat.primitives import hashes
            from cryptography.hazmat.primitives.asymmetric import rsa
            from cryptography.hazmat.primitives import serialization
            import datetime
        except ImportError:
            raise ImportError(
                "cryptography package required for certificate generation. "
                "Install with: pip install cryptography"
            )

        output_dir = Path(output_dir or ".")
        output_dir.mkdir(parents=True, exist_ok=True)

        cert_path = output_dir / f"{hostname}.crt"
        key_path = output_dir / f"{hostname}.key"

        # Generate private key
        key = rsa.generate_private_key(
            public_exponent=65537,
            key_size=key_size,
        )

        # Generate certificate
        subject = issuer = x509.Name([
            x509.NameAttribute(NameOID.COUNTRY_NAME, u"US"),
            x509.NameAttribute(NameOID.STATE_OR_PROVINCE_NAME, u"CA"),
            x509.NameAttribute(NameOID.LOCALITY_NAME, u"San Francisco"),
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, u"Web Snapshot"),
            x509.NameAttribute(NameOID.COMMON_NAME, hostname),
        ])

        cert = x509.CertificateBuilder().subject_name(
            subject
        ).issuer_name(
            issuer
        ).public_key(
            key.public_key()
        ).serial_number(
            x509.random_serial_number()
        ).not_valid_before(
            datetime.datetime.utcnow()
        ).not_valid_after(
            datetime.datetime.utcnow() + datetime.timedelta(days=days_valid)
        ).add_extension(
            x509.SubjectAlternativeName([
                x509.DNSName(hostname),
                x509.DNSName(f"*.{hostname}"),
                x509.IPAddress(ipaddress.ip_address("127.0.0.1")),
                x509.IPAddress(ipaddress.ip_address("::1")),
            ]),
            critical=False,
        ).sign(key, hashes.SHA256())

        # Write private key
        with open(key_path, "wb") as f:
            f.write(key.private_bytes(
                encoding=serialization.Encoding.PEM,
                format=serialization.PrivateFormat.TraditionalOpenSSL,
                encryption_algorithm=serialization.NoEncryption()
            ))

        # Write certificate
        with open(cert_path, "wb") as f:
            f.write(cert.public_bytes(serialization.Encoding.PEM))

        logger.warning(
            f"Generated self-signed certificate for {hostname}. "
            "DO NOT USE IN PRODUCTION!"
        )

        return str(cert_path), str(key_path)


def get_tls_config() -> TLSConfig:
    """Get the global TLS configuration."""
    return TLSConfig.from_env()


def generate_self_signed_cert(
    hostname: str = "localhost",
    output_dir: str = "certs"
) -> Tuple[str, str]:
    """
    Generate a self-signed certificate for development.

    Args:
        hostname: Certificate hostname
        output_dir: Output directory

    Returns:
        Tuple of (certificate_path, key_path)
    """
    return SelfSignedCertGenerator.generate(hostname, output_dir)


if __name__ == "__main__":
    # Example usage
    import ipaddress

    logging.basicConfig(level=logging.INFO)

    # Test loading from environment
    config = TLSConfig.from_env()
    is_valid, error = config.validate()

    if not config.enabled:
        print("TLS not enabled")
    elif not is_valid:
        print(f"TLS config invalid: {error}")
    else:
        print(f"TLS config valid: cert={config.cert_file}, key={config.key_file}")

    # Generate self-signed cert for testing
    print("\nGenerating self-signed certificate...")
    cert, key = generate_self_signed_cert()
    print(f"Generated: cert={cert}, key={key}")

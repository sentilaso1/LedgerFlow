"""Batch ingestion of public data sources into the landing zone and bronze Iceberg tables."""

import os
from dataclasses import dataclass, field
from pathlib import Path

USER_AGENT = "LedgerFlow/0.1 (+https://github.com/sentilaso1/LedgerFlow)"
REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SEC_LANDING_DIR = Path("data/landing/sec")


def load_env_file(path: Path) -> dict[str, str]:
    """Parse a simple KEY=VALUE file (comments and blank lines ignored)."""
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        values[key.strip()] = value.strip().strip("'\"")
    return values


@dataclass(frozen=True)
class Settings:
    iceberg_rest_uri: str
    s3_endpoint: str
    s3_access_key: str
    s3_secret_key: str
    s3_region: str
    s3_bucket: str
    sec_contact_email: str = field(default="", repr=False)
    sec_landing_dir: Path = DEFAULT_SEC_LANDING_DIR


def load_settings(env_file: Path = Path(".env")) -> Settings:
    """Real environment variables win over `.env`, which wins over the dev defaults."""
    file_values = load_env_file(env_file)

    def get(key: str, default: str) -> str:
        return os.environ.get(key) or file_values.get(key) or default

    sec_email = (
        os.environ["SEC_CONTACT_EMAIL"].strip()
        if "SEC_CONTACT_EMAIL" in os.environ
        else file_values.get("SEC_CONTACT_EMAIL", "").strip()
    )

    return Settings(
        iceberg_rest_uri=get("ICEBERG_REST_URI", f"http://localhost:{get('ICEBERG_REST_PORT', '8181')}"),
        s3_endpoint=get("S3_ENDPOINT", f"http://localhost:{get('S3_PORT', '8333')}"),
        s3_access_key=get("S3_ACCESS_KEY", "ledgerflow"),
        s3_secret_key=get("S3_SECRET_KEY", "ledgerflow-dev-secret"),
        s3_region=get("S3_REGION", "us-east-1"),
        s3_bucket=get("S3_BUCKET", "lakehouse"),
        sec_contact_email=sec_email,
        sec_landing_dir=Path(get("SEC_LANDING_DIR", str(DEFAULT_SEC_LANDING_DIR))),
    )

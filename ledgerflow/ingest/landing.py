"""Landing zone: raw gzip response pages and run manifests in the S3-compatible object store."""

import json
from typing import Any

import boto3
from botocore.config import Config

from ledgerflow.ingest import Settings

LANDING_PREFIX = "landing/fdic"


def make_s3_client(settings: Settings):
    return boto3.client(
        "s3",
        endpoint_url=settings.s3_endpoint,
        aws_access_key_id=settings.s3_access_key,
        aws_secret_access_key=settings.s3_secret_key,
        region_name=settings.s3_region,
        config=Config(s3={"addressing_style": "path"}, retries={"max_attempts": 5, "mode": "standard"}),
    )


def partition_name(repdte: str | None) -> str:
    return f"repdte={repdte}" if repdte else "all"


def page_key(dataset: str, partition: str, page: int) -> str:
    return f"{LANDING_PREFIX}/{dataset}/{partition}/page={page:05d}.json.gz"


def manifest_key(run_id: str, dataset: str, partition: str) -> str:
    return f"{LANDING_PREFIX}/_manifests/{run_id}/{dataset}/{partition}.json"


def summary_key(run_id: str) -> str:
    return f"{LANDING_PREFIX}/_manifests/{run_id}/summary.json"


class Landing:
    def __init__(self, s3_client, bucket: str):
        self._s3 = s3_client
        self._bucket = bucket

    def put_page(self, dataset: str, partition: str, page: int, gz_body: bytes) -> str:
        key = page_key(dataset, partition, page)
        self._s3.put_object(Bucket=self._bucket, Key=key, Body=gz_body, ContentType="application/gzip")
        return key

    def put_json(self, key: str, document: dict[str, Any]) -> None:
        body = json.dumps(document, indent=2, default=str).encode("utf-8")
        self._s3.put_object(Bucket=self._bucket, Key=key, Body=body, ContentType="application/json")

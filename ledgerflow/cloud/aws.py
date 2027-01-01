"""AWS access with one narrow role per job, and a small Athena client that reports what each query cost."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

REGION = "us-east-1"
WORKGROUP = "ledgerflow"
# Athena list price in us-east-1: $5 per TB read, rounded up to 10 MB for each query.
USD_PER_BYTE = 5 / 1e12
MIN_BILLED_BYTES = 10_000_000


def database(schema: str) -> str:
    """Glue has one level of names, so the local schema goes into the database name."""
    return f"ledgerflow_{schema}"


def billed_usd(scanned_bytes: int) -> float:
    """Price of one successful Athena query."""
    return max(scanned_bytes, MIN_BILLED_BYTES) * USD_PER_BYTE


def role_session(role: str, *, profile: str | None = None) -> tuple[Any, str]:
    """A boto3 session of `ledgerflow-<role>` and the AWS account id."""
    import boto3

    base = boto3.Session(profile_name=profile, region_name=REGION)
    sts = base.client("sts")
    account = sts.get_caller_identity()["Account"]
    creds = sts.assume_role(
        RoleArn=f"arn:aws:iam::{account}:role/ledgerflow-{role}", RoleSessionName=f"ledgerflow-{role}"
    )["Credentials"]
    session = boto3.Session(
        aws_access_key_id=creds["AccessKeyId"],
        aws_secret_access_key=creds["SecretAccessKey"],
        aws_session_token=creds["SessionToken"],
        region_name=REGION,
    )
    return session, account


@dataclass(frozen=True)
class AthenaResult:
    rows: list[tuple[str | None, ...]]
    scanned_bytes: int
    seconds: float


class AthenaError(RuntimeError):
    """Athena refused or failed a query."""


class Athena:
    """Runs one statement at a time in the scan-limited workgroup."""

    def __init__(self, client: Any, *, sleep: Any = time.sleep) -> None:
        self._client = client
        self._sleep = sleep
        self.queries = 0
        self.scanned_bytes = 0
        self.usd = 0.0

    def run(self, sql: str) -> AthenaResult:
        query_id = self._client.start_query_execution(QueryString=sql, WorkGroup=WORKGROUP)["QueryExecutionId"]
        while True:
            execution = self._client.get_query_execution(QueryExecutionId=query_id)["QueryExecution"]
            state = execution["Status"]["State"]
            if state not in ("QUEUED", "RUNNING"):
                break
            self._sleep(0.3)
        stats = execution.get("Statistics", {})
        scanned = int(stats.get("DataScannedInBytes", 0))
        self.queries += 1
        self.scanned_bytes += scanned
        if state != "SUCCEEDED":
            raise AthenaError(execution["Status"].get("StateChangeReason", state))
        self.usd += billed_usd(scanned)

        rows: list[tuple[str | None, ...]] = []
        pages = self._client.get_paginator("get_query_results").paginate(QueryExecutionId=query_id)
        for page in pages:
            for row in page["ResultSet"]["Rows"]:
                rows.append(tuple(cell.get("VarCharValue") for cell in row["Data"]))
        return AthenaResult(rows[1:], scanned, stats.get("TotalExecutionTimeInMillis", 0) / 1000)

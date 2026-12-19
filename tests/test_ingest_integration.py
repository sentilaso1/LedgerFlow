import os

import pytest

pytest.importorskip("pyiceberg")


@pytest.mark.integration
def test_failures_end_to_end():
    """Needs the running stack (make up) and network access to the FDIC API."""
    from ledgerflow.ingest.__main__ import main

    assert main(["fdic", "--datasets", "failures"]) == 0

    import trino

    conn = trino.dbapi.connect(host="localhost", port=int(os.environ.get("TRINO_PORT", "8080")),
                               user="ledgerflow", catalog="iceberg", schema="bronze")
    cur = conn.cursor()
    cur.execute("SELECT count(*) FROM fdic_failures")
    bronze = cur.fetchone()[0]
    cur.execute("SELECT max(expected_rows) FROM ingest_manifest WHERE dataset = 'failures' AND status = 'ok'")
    assert bronze == cur.fetchone()[0]

"""Copy the published snapshots from the local lakehouse to Iceberg tables in S3 and the Glue catalog."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import TYPE_CHECKING, Any

from ledgerflow.cloud.aws import REGION, database
from ledgerflow.ops.store import PublicationRecord

if TYPE_CHECKING:
    import pyarrow as pa

SOURCE_SNAPSHOT = "ledgerflow.source-snapshot-id"
SOURCE_ROWS = "ledgerflow.source-rows"
CHUNK_BYTES = 400_000_000  # Arrow bytes held in memory before a file is written


def glue_catalog(session: Any, account: str) -> Any:
    """PyIceberg catalog on Glue with the publisher's short-lived credentials."""
    from pyiceberg.catalog import load_catalog

    creds = session.get_credentials().get_frozen_credentials()
    return load_catalog(
        "glue",
        **{
            "type": "glue",
            "warehouse": f"s3://ledgerflow-lake-{account}-{REGION}/warehouse",
            "client.region": REGION,
            "client.access-key-id": creds.access_key,
            "client.secret-access-key": creds.secret_key,
            "client.session-token": creds.token,
            # A home connection is slow: several files share it, so one part may take minutes.
            "s3.connect-timeout": "60",
            "s3.request-timeout": "300",
        },
    )


def chunks(batches: Iterator[pa.RecordBatch], limit: int = CHUNK_BYTES) -> Iterator[pa.Table]:
    """Group record batches into tables of roughly `limit` bytes."""
    import pyarrow as pa

    held: list[pa.RecordBatch] = []
    size = 0
    for batch in batches:
        if batch.num_rows == 0:
            continue
        held.append(batch)
        size += batch.nbytes
        if size >= limit:
            yield pa.Table.from_batches(held)
            held, size = [], 0
    if held:
        yield pa.Table.from_batches(held)


def without_field_ids(table: pa.Table) -> pa.Table:
    """Drop the source's Iceberg column ids, so that columns are matched by name.

    The new table numbers its columns afresh. After a column was added to the source the two numberings differ,
    and PyIceberg would pair the wrong columns.
    """
    import pyarrow as pa

    return table.cast(pa.schema([pa.field(f.name, f.type, f.nullable) for f in table.schema]))


def push_table(source: Any, target: Any, publication: PublicationRecord, *, log: Callable[[str], None] = print) -> bool:
    """Copy one published snapshot. Returns False when the target already holds it.

    The table appears in one commit: a broken upload leaves no half-filled table for analysts.
    """
    from pyiceberg.exceptions import NoSuchTableError

    schema, _, name = publication.table_name.partition(".")
    identifier = (database(schema), name)
    try:
        existing = target.load_table(identifier)
        if existing.properties.get(SOURCE_SNAPSHOT) == str(publication.snapshot_id):
            log(f"  SAME   {publication.table_name}")
            return False
        target.drop_table(identifier)
    except NoSuchTableError:
        pass

    table = source.load_table(publication.table_name)
    snapshot = table.snapshot_by_id(publication.snapshot_id)
    if snapshot is None:
        raise RuntimeError(f"{publication.table_name}: published snapshot {publication.snapshot_id} no longer exists")
    scan = table.scan(snapshot_id=publication.snapshot_id)
    with target.create_table_transaction(
        identifier,
        schema=scan.projection(),  # the columns as this snapshot has them
        partition_spec=table.spec(),
        properties={
            "format-version": "2",
            "write.parquet.compression-codec": "zstd",
            SOURCE_SNAPSHOT: str(publication.snapshot_id),
            SOURCE_ROWS: str(publication.row_count),
        },
    ) as tx:
        rows = 0
        for part in chunks(iter(scan.to_arrow_batch_reader())):
            tx.append(without_field_ids(part))
            rows += part.num_rows
        if rows != publication.row_count:
            raise RuntimeError(f"{publication.table_name}: read {rows} rows, published {publication.row_count}")
    log(f"  PUSHED {publication.table_name}: {rows:,} rows")
    return True

"""Spark Structured Streaming sink: Kafka topic `coinbase.matches` -> Iceberg `stream.coinbase_trades`.

Delivery semantics: the Kafka source checkpoints offsets, and every micro batch is written by foreachBatch as
`MERGE INTO ... WHEN NOT MATCHED THEN INSERT` on the natural key (product_id, trade_id). A batch replayed after a
crash between the Iceberg commit and the checkpoint therefore inserts nothing, and a trade delivered twice by
the producer (WebSocket plus REST backfill) is stored once. A record that cannot become a valid trade is never
dropped: its raw value goes to `stream.coinbase_trades_quarantine` with the reason, keyed by its Kafka offset.
The same record then goes, byte for byte, to the dead-letter topic, where Kafka tools can inspect and replay it. The table
holds each record once. The topic may hold a record twice after a crash, so readers identify it by its source_* headers.

Configuration (environment): KAFKA_BOOTSTRAP, KAFKA_TOPIC, KAFKA_DLQ_TOPIC (default: the topic plus `.dlq`; empty
switches it off), ICEBERG_REST_URI, S3_ENDPOINT, S3_ACCESS_KEY,
S3_SECRET_KEY, S3_REGION, CHECKPOINT_DIR, TRIGGER_SECONDS, MAX_OFFSETS_PER_TRIGGER, READY_FILE,
STREAM_NAMESPACE (Iceberg namespace, default `stream`; a test run uses its own).
"""

from __future__ import annotations

import json
import logging
import os
import sys
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from pathlib import Path

from pyspark.sql import DataFrame, SparkSession
from pyspark.sql import functions as F
from pyspark.sql.types import LongType, StringType, StructField, StructType

log = logging.getLogger("coinbase_sink")

CATALOG = "iceberg"
NAMESPACE = f"{CATALOG}.{os.environ.get('STREAM_NAMESPACE', 'stream')}"
TRADES = f"{NAMESPACE}.coinbase_trades"
QUARANTINE = f"{NAMESPACE}.coinbase_trades_quarantine"
BATCHES = f"{NAMESPACE}.sink_batches"
# The WebSocket feed truncates a trade's time and the REST API rounds it, so the same trade can differ by a
# microsecond between the two. The time bounds of the MERGE only prune files; the margin keeps them from hiding a match.
PRUNE_MARGIN = timedelta(seconds=1)
DLQ_HEADERS = ("reason", "source_topic", "source_partition", "source_offset", "batch_id")
REQUIRED = ("product_id", "trade_id", "trade_time", "price", "size")

MESSAGE_SCHEMA = StructType(
    [
        StructField("trade_id", LongType()),
        StructField("product_id", StringType()),
        StructField("price", StringType()),
        StructField("size", StringType()),
        StructField("side", StringType()),
        StructField("time", StringType()),
        StructField("sequence", LongType()),
        StructField("maker_order_id", StringType()),
        StructField("taker_order_id", StringType()),
        StructField("_source", StringType()),
        StructField("_received_at", StringType()),
    ]
)

CREATE_TRADES = f"""
CREATE TABLE IF NOT EXISTS {TRADES} (
    product_id string, trade_id bigint, trade_time timestamp, price decimal(38,12), size decimal(38,12),
    side string, sequence bigint, maker_order_id string, taker_order_id string, source string,
    received_at timestamp, kafka_partition int, kafka_offset bigint, ingested_at timestamp)
USING iceberg
PARTITIONED BY (product_id, days(trade_time))
TBLPROPERTIES ('format-version' = '2')
"""

CREATE_QUARANTINE = f"""
CREATE TABLE IF NOT EXISTS {QUARANTINE} (
    kafka_topic string, kafka_partition int, kafka_offset bigint, raw_value string, reason string,
    query_id string, batch_id bigint, quarantined_at timestamp)
USING iceberg
TBLPROPERTIES ('format-version' = '2')
"""

CREATE_BATCHES = f"""
CREATE TABLE IF NOT EXISTS {BATCHES} (
    query_id string, batch_id bigint, rows_in bigint, rows_invalid bigint, rows_distinct bigint,
    rows_inserted bigint, offsets array<struct<kafka_partition:int, min_offset:bigint, max_offset:bigint>>,
    committed_at timestamp)
USING iceberg
TBLPROPERTIES ('format-version' = '2')
"""


def build_spark() -> SparkSession:
    env = os.environ
    prefix = f"spark.sql.catalog.{CATALOG}"
    return (
        SparkSession.builder.appName("coinbase-sink")
        .config(prefix, "org.apache.iceberg.spark.SparkCatalog")
        .config(f"{prefix}.type", "rest")
        .config(f"{prefix}.uri", env.get("ICEBERG_REST_URI", "http://iceberg-rest:8181"))
        .config(f"{prefix}.io-impl", "org.apache.iceberg.aws.s3.S3FileIO")
        .config(f"{prefix}.s3.endpoint", env.get("S3_ENDPOINT", "http://objectstore:8333"))
        .config(f"{prefix}.s3.path-style-access", "true")
        .config(f"{prefix}.s3.access-key-id", env["S3_ACCESS_KEY"])
        .config(f"{prefix}.s3.secret-access-key", env["S3_SECRET_KEY"])
        .config(f"{prefix}.client.region", env.get("S3_REGION", "us-east-1"))
        .getOrCreate()
    )


def parse_messages(raw: DataFrame, ingested_at: datetime) -> DataFrame:
    """Typed rows from Kafka records. Rows with a missing or unreadable field keep NULLs there, for quarantine."""
    parsed = raw.select(
        F.from_json(F.col("value").cast("string"), MESSAGE_SCHEMA).alias("m"),
        F.col("value").cast("string").alias("raw_value"),
        F.col("key").alias("kafka_key"),
        F.col("value").alias("kafka_value"),
        F.col("topic").alias("kafka_topic"),
        F.col("partition").alias("kafka_partition"),
        F.col("offset").alias("kafka_offset"),
    )
    return parsed.select(
        F.col("m.product_id").alias("product_id"),
        F.col("m.trade_id").alias("trade_id"),
        F.col("m.time").cast("timestamp").alias("trade_time"),
        F.col("m.price").cast("decimal(38,12)").alias("price"),
        F.col("m.size").cast("decimal(38,12)").alias("size"),
        F.col("m.side").alias("side"),
        F.col("m.sequence").alias("sequence"),
        F.col("m.maker_order_id").alias("maker_order_id"),
        F.col("m.taker_order_id").alias("taker_order_id"),
        F.col("m._source").alias("source"),
        F.col("m._received_at").cast("timestamp").alias("received_at"),
        F.col("kafka_partition").cast("int").alias("kafka_partition"),
        F.col("kafka_offset").cast("bigint").alias("kafka_offset"),
        F.lit(ingested_at).cast("timestamp").alias("ingested_at"),
        F.col("raw_value"),
        F.col("kafka_topic"),
        F.col("kafka_key"),
        F.col("kafka_value"),
    )


def split_valid(df: DataFrame) -> tuple[DataFrame, DataFrame]:
    """(valid trades, invalid records with a `reason` naming every missing or unreadable required field)."""
    valid = F.lit(True)
    for name in REQUIRED:
        valid = valid & F.col(name).isNotNull()
    bad_fields = F.concat_ws(",", *[F.when(F.col(name).isNull(), F.lit(name)) for name in REQUIRED])
    reason = F.concat(F.lit("missing_or_invalid:"), bad_fields)
    return df.filter(valid).drop("raw_value", "kafka_topic", "kafka_key", "kafka_value"), df.filter(~valid).withColumn("reason", reason)


def quarantine(spark: SparkSession, invalid: DataFrame, query_id: str, batch_id: int, now: datetime) -> None:
    """Store invalid records once per Kafka offset, so a replayed batch adds nothing."""
    invalid.select(
        "kafka_topic", "kafka_partition", "kafka_offset", "raw_value", "reason",
        F.lit(query_id).alias("query_id"),
        F.lit(batch_id).cast("bigint").alias("batch_id"),
        F.lit(now).cast("timestamp").alias("quarantined_at"),
    ).createOrReplaceTempView("batch_quarantine")
    spark.sql(
        f"MERGE INTO {QUARANTINE} t USING batch_quarantine s ON t.kafka_topic = s.kafka_topic "
        "AND t.kafka_partition = s.kafka_partition AND t.kafka_offset = s.kafka_offset "
        "WHEN NOT MATCHED THEN INSERT *"
    )


def dead_letter_topic(env: Mapping[str, str]) -> str | None:
    """Topic for rejected records, or None when KAFKA_DLQ_TOPIC is set to an empty string."""
    source = env.get("KAFKA_TOPIC", "coinbase.matches")
    topic = env.get("KAFKA_DLQ_TOPIC", f"{source}.dlq").strip()
    if topic == source:
        raise ValueError("KAFKA_DLQ_TOPIC must differ from KAFKA_TOPIC, or the sink would read its own rejects")
    return topic or None


def publish_dead_letters(invalid: DataFrame, batch_id: int, bootstrap: str, topic: str) -> None:
    """Copy rejected records to the dead-letter topic. A failure fails the batch, which Spark then repeats."""
    values = {
        "reason": F.col("reason"),
        "source_topic": F.col("kafka_topic"),
        "source_partition": F.col("kafka_partition").cast("string"),
        "source_offset": F.col("kafka_offset").cast("string"),
        "batch_id": F.lit(str(batch_id)),
    }
    headers = F.array(*[F.struct(F.lit(n).alias("key"), values[n].cast("binary").alias("value")) for n in DLQ_HEADERS])
    (
        invalid.select(F.col("kafka_key").alias("key"), F.col("kafka_value").alias("value"), headers.alias("headers"))
        .write.format("kafka")
        .option("kafka.bootstrap.servers", bootstrap)
        .option("includeHeaders", "true")
        .option("topic", topic)
        .save()
    )


def dedupe(df: DataFrame) -> DataFrame:
    """Keep the earliest Kafka record per (product_id, trade_id)."""
    from pyspark.sql import Window

    w = Window.partitionBy("product_id", "trade_id").orderBy("kafka_partition", "kafka_offset")
    return df.withColumn("_rn", F.row_number().over(w)).filter("_rn = 1").drop("_rn")


def snapshot_id(spark: SparkSession, table: str) -> int | None:
    rows = spark.sql(f"SELECT snapshot_id FROM {table}.snapshots ORDER BY committed_at DESC, snapshot_id DESC LIMIT 1").collect()
    return rows[0][0] if rows else None


def inserted_rows(spark: SparkSession, table: str, snapshot_before: int | None) -> int:
    """Rows added by the MERGE: the latest snapshot's added-records when the MERGE committed one, else 0."""
    rows = spark.sql(
        f"SELECT snapshot_id, summary['added-records'] FROM {table}.snapshots "
        "ORDER BY committed_at DESC, snapshot_id DESC LIMIT 1"
    ).collect()
    if not rows or rows[0][0] == snapshot_before:
        return 0
    return int(rows[0][1] or 0)


def checkpoint_query_id(checkpoint_dir: str) -> str:
    """Streaming query id persisted by Spark in the checkpoint; it stays the same across restarts."""
    return json.loads(Path(checkpoint_dir, "metadata").read_text(encoding="utf-8"))["id"]


def make_batch_writer(checkpoint_dir: str, ready_file: Path, bootstrap: str, dlq_topic: str | None):
    def write_batch(raw: DataFrame, batch_id: int) -> None:
        now = datetime.now(timezone.utc)
        # foreachBatch runs in a cloned session: temp views and SQL must go through it, not the original
        spark = raw.sparkSession
        typed = parse_messages(raw, now).persist()
        try:
            rows_in = typed.count()
            if rows_in == 0:
                log.info("batch %s: empty", batch_id)
                ready_file.touch()
                return
            valid, invalid = split_valid(typed)
            rows_invalid = invalid.count()
            query_id = checkpoint_query_id(checkpoint_dir)
            if rows_invalid:
                quarantine(spark, invalid, query_id, batch_id, now)
                if dlq_topic:
                    publish_dead_letters(invalid, batch_id, bootstrap, dlq_topic)
                log.warning("batch %s: %d record(s) quarantined", batch_id, rows_invalid)
            distinct = dedupe(valid).persist()
            try:
                stats = distinct.agg(
                    F.count("*").alias("n"), F.min("trade_time").alias("lo"), F.max("trade_time").alias("hi")
                ).first()
                rows_distinct = stats["n"]
                offsets = [
                    {"kafka_partition": r["kafka_partition"], "min_offset": r["lo"], "max_offset": r["hi"]}
                    for r in typed.groupBy("kafka_partition")
                    .agg(F.min("kafka_offset").alias("lo"), F.max("kafka_offset").alias("hi"))
                    .collect()
                ]
                inserted = 0
                if rows_distinct:
                    distinct.createOrReplaceTempView("batch_rows")
                    before = snapshot_id(spark, TRADES)
                    lo, hi = stats["lo"] - PRUNE_MARGIN, stats["hi"] + PRUNE_MARGIN
                    spark.sql(
                        f"""
                        MERGE INTO {TRADES} t USING batch_rows s
                        ON t.product_id = s.product_id AND t.trade_id = s.trade_id
                           AND t.trade_time >= TIMESTAMP '{lo.strftime('%Y-%m-%d %H:%M:%S.%f')}'
                           AND t.trade_time <= TIMESTAMP '{hi.strftime('%Y-%m-%d %H:%M:%S.%f')}'
                        WHEN NOT MATCHED THEN INSERT *
                        """
                    )
                    inserted = inserted_rows(spark, TRADES, before)
                record_batch(spark, query_id, batch_id, rows_in, rows_invalid, rows_distinct, inserted, offsets)
                log.info(
                    "batch %s: rows_in=%d invalid=%d in_batch_duplicates=%d inserted=%d already_stored=%d offsets=%s",
                    batch_id, rows_in, rows_invalid, (rows_in - rows_invalid) - rows_distinct, inserted,
                    rows_distinct - inserted, json.dumps(offsets),
                )
            finally:
                distinct.unpersist()
        finally:
            typed.unpersist()
        ready_file.touch()

    return write_batch


def record_batch(spark, query_id, batch_id, rows_in, rows_invalid, rows_distinct, inserted, offsets) -> None:
    """Append one audit row per batch; a replayed batch keeps its first row (MERGE on query_id, batch_id)."""
    schema = (
        "query_id string, batch_id bigint, rows_in bigint, rows_invalid bigint, rows_distinct bigint, "
        "rows_inserted bigint, offsets array<struct<kafka_partition:int, min_offset:bigint, max_offset:bigint>>"
    )
    row = (query_id, batch_id, rows_in, rows_invalid, rows_distinct, inserted, offsets)
    spark.createDataFrame([row], schema).withColumn("committed_at", F.current_timestamp()).createOrReplaceTempView("batch_audit")
    spark.sql(
        f"MERGE INTO {BATCHES} t USING batch_audit s ON t.query_id = s.query_id AND t.batch_id = s.batch_id "
        "WHEN NOT MATCHED THEN INSERT *"
    )


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s", stream=sys.stdout)
    env = os.environ
    ready_file = Path(env.get("READY_FILE", "/tmp/sink_ready"))
    ready_file.unlink(missing_ok=True)

    bootstrap = env.get("KAFKA_BOOTSTRAP", "redpanda:9092")
    dlq_topic = dead_letter_topic(env)

    spark = build_spark()
    spark.sparkContext.setLogLevel("WARN")
    spark.sql(f"CREATE NAMESPACE IF NOT EXISTS {NAMESPACE}")
    spark.sql(CREATE_TRADES)
    spark.sql(CREATE_QUARANTINE)
    spark.sql(CREATE_BATCHES)

    reader = (
        spark.readStream.format("kafka")
        .option("kafka.bootstrap.servers", bootstrap)
        .option("subscribe", env.get("KAFKA_TOPIC", "coinbase.matches"))
        .option("startingOffsets", "earliest")
        .option("maxOffsetsPerTrigger", env.get("MAX_OFFSETS_PER_TRIGGER", "200000"))
        .option("failOnDataLoss", "true")
        .load()
    )
    checkpoint_dir = env.get("CHECKPOINT_DIR", "/checkpoints/coinbase_sink")
    trigger = f"{int(env.get('TRIGGER_SECONDS', '30'))} seconds"
    query = (
        reader.writeStream.foreachBatch(make_batch_writer(checkpoint_dir, ready_file, bootstrap, dlq_topic))
        .option("checkpointLocation", checkpoint_dir)
        .trigger(processingTime=trigger)
        .start()
    )
    log.info("query %s started, trigger %s", query.id, trigger)
    # readiness is signalled by the first completed trigger (a committed batch, or an idle one)
    query.awaitTermination()
    return 1


if __name__ == "__main__":
    sys.exit(main())

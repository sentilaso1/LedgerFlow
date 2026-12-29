-- Tables of one colour database (serving_a or serving_b). Placeholder: db.

-- name: trades
-- The key is (product_id, trade_id) only. The same trade can arrive with a trade_time one microsecond apart
-- (WebSocket vs REST), so trade_time must not be part of the key, and for the same reason the table is not
-- partitioned by time. Trade ids grow with time, so the minmax index on trade_time restores time pruning.
CREATE TABLE ${db}.trades
(
    product_id LowCardinality(String),
    trade_id Int64 CODEC(DoubleDelta, ZSTD(1)),
    trade_time DateTime64(6, 'UTC') CODEC(DoubleDelta, ZSTD(1)),
    price Decimal(24, 8) CODEC(ZSTD(1)),
    size Decimal(24, 8) CODEC(ZSTD(1)),
    notional Decimal(38, 16) CODEC(ZSTD(1)),
    side LowCardinality(String),
    taker_side LowCardinality(String),
    sequence Nullable(Int64) CODEC(ZSTD(1)),
    source LowCardinality(String),
    received_at Nullable(DateTime64(6, 'UTC')) CODEC(ZSTD(1)),
    ingested_at DateTime64(6, 'UTC') CODEC(Delta, ZSTD(1)),
    INDEX idx_trade_time trade_time TYPE minmax GRANULARITY 1
)
ENGINE = ReplacingMergeTree(ingested_at)
ORDER BY (product_id, trade_id);

-- name: bars_1m
CREATE TABLE ${db}.bars_1m
(
    product_id LowCardinality(String),
    bar_minute DateTime('UTC'),
    open_state AggregateFunction(argMin, Decimal(24, 8), Int64),
    high_state AggregateFunction(max, Decimal(24, 8)),
    low_state AggregateFunction(min, Decimal(24, 8)),
    close_state AggregateFunction(argMax, Decimal(24, 8), Int64),
    volume_state AggregateFunction(sum, Decimal(24, 8)),
    notional_state AggregateFunction(sum, Decimal(38, 16)),
    buy_volume_state AggregateFunction(sum, Decimal(24, 8)),
    sell_volume_state AggregateFunction(sum, Decimal(24, 8)),
    trade_count_state AggregateFunction(count),
    first_trade_id_state AggregateFunction(min, Int64),
    last_trade_id_state AggregateFunction(max, Int64)
)
ENGINE = AggregatingMergeTree
ORDER BY (product_id, bar_minute);

-- name: bars_1m_mv
-- Trap: a materialized view sees each inserted block before ReplacingMergeTree removes duplicates, so a
-- repeated insert would count twice here. A colour is therefore loaded exactly once, into empty tables, from a
-- snapshot that is already unique on (product_id, trade_id).
CREATE MATERIALIZED VIEW ${db}.bars_1m_mv TO ${db}.bars_1m AS
SELECT
    product_id,
    toStartOfMinute(trade_time) AS bar_minute,
    argMinState(price, trade_id) AS open_state,
    maxState(price) AS high_state,
    minState(price) AS low_state,
    argMaxState(price, trade_id) AS close_state,
    sumState(size) AS volume_state,
    sumState(notional) AS notional_state,
    sumState(if(toUInt8(taker_side = 'buy'), size, CAST(0 AS Decimal(24, 8)))) AS buy_volume_state,
    sumState(if(toUInt8(taker_side = 'sell'), size, CAST(0 AS Decimal(24, 8)))) AS sell_volume_state,
    countState() AS trade_count_state,
    minState(trade_id) AS first_trade_id_state,
    maxState(trade_id) AS last_trade_id_state
FROM ${db}.trades
GROUP BY product_id, bar_minute;

-- name: bars_1m_v
-- vwap as in ds.crypto_bars_1m: exact quotient, rounded half up to 8 decimals.
CREATE VIEW ${db}.bars_1m_v AS
SELECT
    product_id,
    bar_minute,
    argMinMerge(open_state) AS open,
    maxMerge(high_state) AS high,
    minMerge(low_state) AS low,
    argMaxMerge(close_state) AS close,
    sumMerge(volume_state) AS volume,
    sumMerge(notional_state) AS notional,
    CAST(
        round(sumMerge(notional_state) / nullIf(sumMerge(volume_state), 0), 8) AS Nullable(Decimal(24, 8))
    ) AS vwap,
    countMerge(trade_count_state) AS trade_count,
    sumMerge(buy_volume_state) AS buy_volume,
    sumMerge(sell_volume_state) AS sell_volume,
    minMerge(first_trade_id_state) AS first_trade_id,
    maxMerge(last_trade_id_state) AS last_trade_id
FROM ${db}.bars_1m
GROUP BY product_id, bar_minute;

-- name: sec_facts
-- Every version of every fact. metric cannot be NULL: fct_financial_fact inner joins the concept seed.
CREATE TABLE ${db}.sec_facts
(
    metric LowCardinality(String),
    cik String,
    concept LowCardinality(String),
    unit LowCardinality(String),
    period_start Nullable(Date32),
    period_end Date32,
    duration_days Nullable(Int32),
    value Decimal(38, 6) CODEC(ZSTD(1)),
    version_no UInt32,
    priority Int32,
    known_from Date32,
    known_to Nullable(Date32),
    first_accn String CODEC(ZSTD(1)),
    first_form LowCardinality(Nullable(String)),
    fy Nullable(Int32),
    fp LowCardinality(Nullable(String)),
    INDEX idx_first_accn first_accn TYPE bloom_filter(0.01) GRANULARITY 1,
    INDEX idx_known_from known_from TYPE minmax GRANULARITY 1,
    PROJECTION by_company (SELECT * ORDER BY cik, metric, period_end, known_from)
)
ENGINE = MergeTree
ORDER BY (metric, cik, period_end, known_from);

-- name: sec_facts_latest
-- Keyed by the fact key of marts.fct_financial_fact: (cik, concept, unit, period_start, period_end). A sorting
-- key cannot hold NULL, so the NULL period_start of an instant is stored as 2299-12-31, a date no real period
-- can start on (a start is never after its end).
CREATE TABLE ${db}.sec_facts_latest
(
    cik String,
    concept LowCardinality(String),
    unit LowCardinality(String),
    period_start_key Date32,
    period_end Date32,
    metric LowCardinality(String),
    duration_days Nullable(Int32),
    value Decimal(38, 6) CODEC(ZSTD(1)),
    version_no UInt32,
    known_from Date32
)
ENGINE = ReplacingMergeTree(version_no)
ORDER BY (cik, concept, unit, period_start_key, period_end);

-- name: sec_metric_year
-- Annual (350 to 380 day) facts. The sorting key identifies one fact, so a merge only cancels a version against
-- its own replacement; a shorter key would collapse different companies into each other.
CREATE TABLE ${db}.sec_metric_year
(
    metric LowCardinality(String),
    unit LowCardinality(String),
    fiscal_year UInt16,
    cik String,
    concept LowCardinality(String),
    period_start Date32,
    period_end Date32,
    value Decimal(38, 6) CODEC(ZSTD(1)),
    sign Int8
)
ENGINE = CollapsingMergeTree(sign)
ORDER BY (metric, unit, fiscal_year, cik, concept, period_start, period_end);

-- name: company_annual
CREATE TABLE ${db}.company_annual
(
    cik String,
    company_name String,
    primary_ticker Nullable(String),
    sic_division LowCardinality(String),
    fiscal_year Int32,
    fy_period_end Date32,
    is_latest_fiscal_year Bool,
    revenue Nullable(Decimal(38, 6)),
    net_income Nullable(Decimal(38, 6)),
    operating_income Nullable(Decimal(38, 6)),
    operating_cash_flow Nullable(Decimal(38, 6)),
    eps_diluted Nullable(Decimal(38, 6)),
    total_assets Nullable(Decimal(38, 6)),
    total_liabilities Nullable(Decimal(38, 6)),
    total_equity Nullable(Decimal(38, 6)),
    net_margin_pct Nullable(Decimal(24, 10)),
    roa_pct Nullable(Decimal(24, 10)),
    roe_pct Nullable(Decimal(24, 10)),
    restated_fact_count Int64,
    is_plausible Bool,
    dq_flags Nullable(String)
)
ENGINE = MergeTree
ORDER BY (fiscal_year, cik);

-- name: company_dim
CREATE TABLE ${db}.company_dim
(
    cik String,
    name String,
    primary_ticker String,
    sic_division LowCardinality(String)
)
ENGINE = MergeTree
ORDER BY cik;

-- name: institution_dim
CREATE TABLE ${db}.institution_dim
(
    cert UInt64,
    name String,
    state String
)
ENGINE = MergeTree
ORDER BY cert;

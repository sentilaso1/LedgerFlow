-- One load statement per table. Placeholders: db, snapshot, slices, slice.
-- s3_validate_etag_on_read = 0: SeaweedFS reports a false "file was replaced during read" otherwise. Skipping
-- the check is safe because Iceberg data files are immutable, and totals are verified after loading.

-- name: trades
INSERT INTO ${db}.trades
    (product_id, trade_id, trade_time, price, size, notional, side, taker_side, sequence, source,
     received_at, ingested_at)
SELECT
    product_id, trade_id, trade_time, price, size, notional, side, taker_side, sequence, source,
    received_at, ingested_at
FROM lake.`marts.fct_crypto_trade`
SETTINGS iceberg_snapshot_id = ${snapshot}, s3_validate_etag_on_read = 0;

-- name: sec_facts
INSERT INTO ${db}.sec_facts
    (metric, cik, concept, unit, period_start, period_end, duration_days, value, version_no, priority,
     known_from, known_to, first_accn, first_form, fy, fp)
SELECT
    metric, cik, concept, unit, period_start, period_end, duration_days, value, version_no, priority,
    known_from, known_to, first_accn, first_form, fy, fp
FROM lake.`marts.fct_financial_fact`
SETTINGS iceberg_snapshot_id = ${snapshot}, s3_validate_etag_on_read = 0;

-- name: sec_facts_latest
-- All versions go in; ReplacingMergeTree(version_no) keeps the newest per key and FINAL applies it on read.
INSERT INTO ${db}.sec_facts_latest
    (cik, concept, unit, period_start_key, period_end, metric, duration_days, value, version_no, known_from)
SELECT
    cik, concept, unit, ifNull(period_start, toDate32('2299-12-31')), period_end, metric, duration_days,
    value, version_no, known_from
FROM ${db}.sec_facts;

-- name: sec_metric_year
-- Run once per hash slice of cik so the window never holds more than a slice. Version 1 adds +1; a later
-- version cancels its predecessor with -1 and adds itself. Rows are written in version order, which
-- CollapsingMergeTree needs to pair them correctly.
INSERT INTO ${db}.sec_metric_year
    (metric, unit, fiscal_year, cik, concept, period_start, period_end, value, sign)
SELECT
    metric, unit, toYear(period_end - 45), cik, concept, assumeNotNull(period_start), period_end,
    change.2, change.1
FROM
(
    SELECT
        metric, unit, cik, concept, period_start, period_end, version_no, value,
        lagInFrame(value) OVER (
            PARTITION BY cik, concept, unit, period_start, period_end
            ORDER BY version_no
            ROWS BETWEEN 1 PRECEDING AND CURRENT ROW
        ) AS previous_value
    FROM ${db}.sec_facts
    WHERE duration_days BETWEEN 350 AND 380 AND cityHash64(cik) % ${slices} = ${slice}
)
ARRAY JOIN if(
    version_no = 1,
    [(toInt8(1), value)],
    [(toInt8(-1), previous_value), (toInt8(1), value)]
) AS change
ORDER BY metric, unit, toYear(period_end - 45), cik, concept, assumeNotNull(period_start), period_end,
    version_no, change.1;

-- name: company_annual
INSERT INTO ${db}.company_annual
    (cik, company_name, primary_ticker, sic_division, fiscal_year, fy_period_end, is_latest_fiscal_year,
     revenue, net_income, operating_income, operating_cash_flow, eps_diluted, total_assets,
     total_liabilities, total_equity, net_margin_pct, roa_pct, roe_pct, restated_fact_count, is_plausible,
     dq_flags)
SELECT
    cik, company_name, primary_ticker, sic_division, fiscal_year, fy_period_end, is_latest_fiscal_year,
    revenue, net_income, operating_income, operating_cash_flow, eps_diluted, total_assets,
    total_liabilities, total_equity, net_margin_pct, roa_pct, roe_pct, restated_fact_count, is_plausible,
    dq_flags
FROM lake.`marts.agg_company_annual`
SETTINGS iceberg_snapshot_id = ${snapshot}, s3_validate_etag_on_read = 0;

-- name: company_dim
INSERT INTO ${db}.company_dim (cik, name, primary_ticker, sic_division)
SELECT cik, ifNull(name, ''), ifNull(primary_ticker, ''), sic_division
FROM lake.`marts.dim_company`
SETTINGS iceberg_snapshot_id = ${snapshot}, s3_validate_etag_on_read = 0;

-- name: institution_dim
INSERT INTO ${db}.institution_dim (cert, name, state)
SELECT cert, ifNull(institution_name_current, ''), ifNull(pstalp, '')
FROM lake.`marts.dim_institution`
WHERE is_current
SETTINGS iceberg_snapshot_id = ${snapshot}, s3_validate_etag_on_read = 0;

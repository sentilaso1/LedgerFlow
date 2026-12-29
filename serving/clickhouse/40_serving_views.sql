-- Stable views in database `serving` over the live colour. Placeholder: db.
-- SQL SECURITY DEFINER lets a user with SELECT on serving.* only read through them.

-- name: trades
CREATE OR REPLACE VIEW serving.trades DEFINER = CURRENT_USER SQL SECURITY DEFINER AS
SELECT * FROM ${db}.trades FINAL;

-- name: bars_1m
CREATE OR REPLACE VIEW serving.bars_1m DEFINER = CURRENT_USER SQL SECURITY DEFINER AS
SELECT * FROM ${db}.bars_1m_v;

-- name: sec_facts
CREATE OR REPLACE VIEW serving.sec_facts DEFINER = CURRENT_USER SQL SECURITY DEFINER AS
SELECT * FROM ${db}.sec_facts;

-- name: sec_facts_latest
CREATE OR REPLACE VIEW serving.sec_facts_latest DEFINER = CURRENT_USER SQL SECURITY DEFINER AS
SELECT
    cik,
    dictGetOrDefault('${db}.dict_company', 'name', tuple(cik), '') AS company_name,
    concept,
    unit,
    nullIf(period_start_key, toDate32('2299-12-31')) AS period_start,
    period_end,
    metric,
    duration_days,
    value,
    version_no,
    known_from
FROM ${db}.sec_facts_latest FINAL;

-- name: sec_metric_year
CREATE OR REPLACE VIEW serving.sec_metric_year DEFINER = CURRENT_USER SQL SECURITY DEFINER AS
SELECT metric, unit, fiscal_year, sum(value * sign) AS total_value, sum(sign) AS fact_count
FROM ${db}.sec_metric_year
GROUP BY metric, unit, fiscal_year
HAVING fact_count != 0;

-- name: company_annual
CREATE OR REPLACE VIEW serving.company_annual DEFINER = CURRENT_USER SQL SECURITY DEFINER AS
SELECT * FROM ${db}.company_annual;

-- name: institutions
CREATE OR REPLACE VIEW serving.institutions DEFINER = CURRENT_USER SQL SECURITY DEFINER AS
SELECT * FROM ${db}.dict_institution;

-- name: sec_facts_as_of
-- known_from is inclusive, known_to exclusive and NULL while the version is current.
CREATE OR REPLACE VIEW serving.sec_facts_as_of DEFINER = CURRENT_USER SQL SECURITY DEFINER AS
SELECT * FROM ${db}.sec_facts
WHERE known_from <= {as_of:Date} AND (known_to IS NULL OR {as_of:Date} < known_to);

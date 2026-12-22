-- Invariant 7a: per key (cik, concept, unit, period_start, period_end) the versions of fct_financial_fact are
-- numbered 1..n without gaps, known_to of version n equals known_from of version n+1, consecutive versions
-- have different values, known_from < known_to, and exactly the last version is open (known_to NULL).
-- The key is hashed to a bigint (xxhash64) only to keep the window small enough for a 1.4 GB Trino query;
-- the model's own sk is unique per key and version, so a collision would show as a numbering violation.
with ordered as (
    select
        xxhash64(to_utf8(concat_ws('|', cik, concept, unit, coalesce(cast(period_start as varchar), ''),
            cast(period_end as varchar)))) as key_hash,
        version_no, value, known_from, known_to
    from {{ ref('fct_financial_fact') }}
),

checked as (
    select
        key_hash, version_no, known_from, known_to,
        lead(version_no) over w as next_no,
        lead(known_from) over w as next_from,
        lead(value) over w as next_value,
        value,
        row_number() over w as pos
    from ordered
    window w as (partition by key_hash order by version_no)
)

select *
from checked
where pos <> version_no
    or (next_no is not null and (next_no <> version_no + 1 or known_to is distinct from next_from or next_value = value))
    or (next_no is null and known_to is not null)
    or (known_to is not null and known_to <= known_from)

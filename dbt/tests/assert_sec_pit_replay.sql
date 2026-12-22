-- Invariant 7b: replaying the facts on the day before a restatement was filed returns the previous value.
-- For every key with a version 2, as of (known_from of version 2 - 1 day) version 1 is visible and version 2 is
-- not; as of known_from of version 2 + 1 day version 2 is visible and version 1 is not. The day-before replay
-- only applies when version 1 was itself public by then (known_from(v1) + 1 <= known_from(v2) - 1, that is the
-- two filings are at least 2 days apart); a one-day gap is exercised by the second replay only.
select v1.cik, v1.concept, v1.unit, v1.period_start, v1.period_end, v1.known_from as from_1, v2.known_from as from_2
from {{ ref('fct_financial_fact') }} as v1
join {{ ref('fct_financial_fact') }} as v2
    on v2.cik = v1.cik and v2.concept = v1.concept and v2.unit = v1.unit
    and v2.period_end = v1.period_end
    and v2.period_start is not distinct from v1.period_start
    and v2.version_no = 2
where v1.version_no = 1
    and (
        (date_diff('day', v1.known_from, v2.known_from) >= 2
            and not (
                {{ sec_fact_visible('v1', "date_add('day', -1, v2.known_from)") }}
                and not ({{ sec_fact_visible('v2', "date_add('day', -1, v2.known_from)") }})
                and v1.value <> v2.value))
        or not (
            {{ sec_fact_visible('v2', "date_add('day', 1, v2.known_from)") }}
            and not ({{ sec_fact_visible('v1', "date_add('day', 1, v2.known_from)") }}))
    )

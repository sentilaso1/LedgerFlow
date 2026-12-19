{# SCD2 over institution-level FDIC structure events. A version is the state after an event; consecutive
   events that leave the tracked attributes unchanged are folded into one version. The FDIC history
   feed carries no institution-name change record at institution level, so the name comes from the
   current directory and is repeated on every version. #}
with events as (
    select
        cert,
        effdate,
        transnum,
        id,
        "class" as class_code,
        regagent,
        insagent1,
        pstalp
    from {{ ref('fdic_history') }}
),

-- several events can share an effective date: the last one by transaction number is the state that day
day_final as (
    select cert, effdate, class_code, regagent, insagent1, pstalp
    from (
        select
            *,
            row_number() over (
                partition by cert, effdate order by coalesce(transnum, 0) desc, id desc
            ) as rn
        from events
    )
    where rn = 1
),

with_prev as (
    select
        *,
        lag(class_code) over w as prev_class,
        lag(regagent) over w as prev_regagent,
        lag(insagent1) over w as prev_insagent1,
        lag(pstalp) over w as prev_pstalp,
        row_number() over w as seq
    from day_final
    window w as (partition by cert order by effdate)
),

changes as (
    select cert, effdate as valid_from, class_code, regagent, insagent1, pstalp
    from with_prev
    where seq = 1
        or class_code is distinct from prev_class
        or regagent is distinct from prev_regagent
        or insagent1 is distinct from prev_insagent1
        or pstalp is distinct from prev_pstalp
),

-- institutions in the directory that have no institution-level event at all
fallback as (
    select
        i.cert,
        coalesce(i.estymd, date '1900-01-01') as valid_from,
        i.bkclass as class_code,
        i.regagnt as regagent,
        cast(null as varchar) as insagent1,
        i.stalp as pstalp
    from {{ ref('fdic_institutions') }} as i
    where i.cert not in (select cert from changes)
),

all_versions as (
    select * from changes
    union all
    select * from fallback
),

versioned as (
    select
        *,
        coalesce(lead(valid_from) over (partition by cert order by valid_from), date '9999-12-31') as valid_to
    from all_versions
)

select
    to_hex(md5(to_utf8(cast(v.cert as varchar) || '|' || cast(v.valid_from as varchar)))) as institution_sk,
    v.cert,
    v.valid_from,
    v.valid_to,
    v.valid_to = date '9999-12-31' as is_current,
    v.class_code,
    v.regagent,
    v.insagent1,
    v.pstalp,
    i.name as institution_name_current,
    i.city,
    i.stname,
    i.active as is_active,
    i.estymd,
    i.fed_rssd
from versioned as v
left join {{ ref('fdic_institutions') }} as i
    on i.cert = v.cert

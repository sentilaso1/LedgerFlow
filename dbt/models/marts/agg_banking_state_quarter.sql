{# Grain: one row per state (STALP, home state of the institution) per report date. Rows with no state are kept
   under 'UNK' so state totals add up to the industry total. iso_code is the ISO 3166-2 code used by map charts;
   NULL for the Pacific freely associated states, which are not US subdivisions. #}
with states (stalp, state_name) as (
    values
    ('AK', 'Alaska'), ('AL', 'Alabama'), ('AR', 'Arkansas'), ('AS', 'American Samoa'), ('AZ', 'Arizona'),
    ('CA', 'California'), ('CO', 'Colorado'), ('CT', 'Connecticut'), ('DC', 'District of Columbia'),
    ('DE', 'Delaware'), ('FL', 'Florida'), ('FM', 'Federated States of Micronesia'), ('GA', 'Georgia'),
    ('GU', 'Guam'), ('HI', 'Hawaii'), ('IA', 'Iowa'), ('ID', 'Idaho'), ('IL', 'Illinois'), ('IN', 'Indiana'),
    ('KS', 'Kansas'), ('KY', 'Kentucky'), ('LA', 'Louisiana'), ('MA', 'Massachusetts'), ('MD', 'Maryland'),
    ('ME', 'Maine'), ('MH', 'Marshall Islands'), ('MI', 'Michigan'), ('MN', 'Minnesota'), ('MO', 'Missouri'),
    ('MP', 'Northern Mariana Islands'), ('MS', 'Mississippi'), ('MT', 'Montana'), ('NC', 'North Carolina'),
    ('ND', 'North Dakota'), ('NE', 'Nebraska'), ('NH', 'New Hampshire'), ('NJ', 'New Jersey'),
    ('NM', 'New Mexico'), ('NV', 'Nevada'), ('NY', 'New York'), ('OH', 'Ohio'), ('OK', 'Oklahoma'),
    ('OR', 'Oregon'), ('PA', 'Pennsylvania'), ('PR', 'Puerto Rico'), ('PW', 'Palau'), ('RI', 'Rhode Island'),
    ('SC', 'South Carolina'), ('SD', 'South Dakota'), ('TN', 'Tennessee'), ('TX', 'Texas'), ('UT', 'Utah'),
    ('VA', 'Virginia'), ('VI', 'U.S. Virgin Islands'), ('VT', 'Vermont'), ('WA', 'Washington'),
    ('WI', 'Wisconsin'), ('WV', 'West Virginia'), ('WY', 'Wyoming')
),

banks as (
    select
        coalesce(stalp, 'UNK') as stalp,
        repdte,
        {{ bank_sums() }}
    from {{ ref('fct_bank_quarter') }}
    group by 1, 2
)

select
    b.stalp,
    coalesce(s.state_name, 'Unknown') as state_name,
    case when b.stalp in ('FM', 'MH', 'PW', 'UNK') then null else 'US-' || b.stalp end as iso_code,
    b.repdte,
    b.repdte = max(b.repdte) over () as is_latest_quarter,
    b.institutions,
    b.total_assets,
    b.total_deposits,
    b.total_equity,
    b.total_loans,
    b.net_income_ytd,
    b.net_income_annualized,
    b.noncurrent_assets,
    b.assets_reporting_noncurrent,
    b.uninsured_deposits,
    b.deposits_reporting_uninsured,
    {{ bank_ratios() }},
    b.banks_with_balance_gap
from banks as b
left join states as s on s.stalp = b.stalp

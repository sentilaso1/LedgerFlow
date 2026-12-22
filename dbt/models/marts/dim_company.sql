{# One row per SEC registrant (current attributes, a type 1 dimension: the SEC publishes only the present
   state). sic_division is the standard SIC division letter derived from the 4 digit code; registrants
   without a valid SIC code get 'Unclassified'. primary_ticker is the first ticker the SEC lists. #}
select
    s.cik,
    s.name,
    s.entity_type,
    nullif(split_part(s.tickers, ',', 1), '') as primary_ticker,
    s.tickers,
    s.exchanges,
    s.sic,
    s.sic_description,
    case
        when s.sic is null then 'Unclassified'
        when cast(s.sic as integer) between 100 and 999 then 'Agriculture, Forestry, Fishing'
        when cast(s.sic as integer) between 1000 and 1499 then 'Mining'
        when cast(s.sic as integer) between 1500 and 1799 then 'Construction'
        when cast(s.sic as integer) between 2000 and 3999 then 'Manufacturing'
        when cast(s.sic as integer) between 4000 and 4999 then 'Transportation, Communications, Utilities'
        when cast(s.sic as integer) between 5000 and 5199 then 'Wholesale Trade'
        when cast(s.sic as integer) between 5200 and 5999 then 'Retail Trade'
        when cast(s.sic as integer) between 6000 and 6799 then 'Finance, Insurance, Real Estate'
        when cast(s.sic as integer) between 7000 and 8999 then 'Services'
        when cast(s.sic as integer) between 9100 and 9729 then 'Public Administration'
        else 'Unclassified'
    end as sic_division,
    s.fiscal_year_end,
    s.state_of_incorporation,
    s.category,
    c.cik is not null as has_financial_facts
from {{ ref('sec_submissions') }} as s
left join (select distinct cik from {{ ref('fct_financial_fact') }}) as c on c.cik = s.cik

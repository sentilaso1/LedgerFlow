-- Dictionaries of one colour database. Placeholders: db, user, password (quoted literals, never logged).

-- name: dict_company
CREATE DICTIONARY ${db}.dict_company
(
    cik String,
    name String,
    primary_ticker String,
    sic_division String
)
PRIMARY KEY cik
SOURCE(CLICKHOUSE(DB '${db}' TABLE 'company_dim' USER ${user} PASSWORD ${password}))
LAYOUT(COMPLEX_KEY_HASHED())
LIFETIME(0);

-- name: dict_institution
CREATE DICTIONARY ${db}.dict_institution
(
    cert UInt64,
    name String,
    state String
)
PRIMARY KEY cert
SOURCE(CLICKHOUSE(DB '${db}' TABLE 'institution_dim' USER ${user} PASSWORD ${password}))
LAYOUT(HASHED())
LIFETIME(0);

# 0002. Real public data only

Status: Accepted

## Context

A platform demonstrated on synthetic data proves nothing about real-world issues: restatements, late
filings, definition changes, gaps in streams. Public financial data is free and rich enough.

## Decision

LedgerFlow ingests only real public data. No synthetic or generated records are used anywhere,
including tests of ingestion paths against sources (unit tests may use tiny hand-written fixtures of
real record shapes).

Sources and access status (checked from the development machine):

| Domain | Source | Access |
| --- | --- | --- |
| Banking | FDIC BankFind API (financials, institutions, structure events, failures, branch deposits) | Reachable, HTTP 200 |
| Treasury and macro | US Treasury Fiscal Data API (Daily Treasury Statement, Debt to the Penny) | Reachable |
| Treasury and macro | Treasury yield curve CSV, ECB daily reference rates | Reachable |
| Companies | SEC EDGAR bulk company facts | Reachable; SEC requires a User-Agent with a contact email |
| Markets | Coinbase Exchange public REST and WebSocket | REST reachable; WebSocket to be verified in the streaming phase |

Rejected sources:

- Stooq equity prices: blocks automated clients with a JavaScript challenge.
- CFPB complaints: access denied from the development network.

SEC access is gated: the contact email in the User-Agent must be approved by the owner before the
company domain is built.

## Consequences

- Data volumes and quirks are real, so measurements are meaningful.
- We depend on third-party availability and rate limits; bronze keeps raw payloads so we do not refetch.
- Some natural domains (equity prices) are out of scope until a legitimate free source exists.

## Alternatives

- Synthetic data generators: rejected, they hide the problems the platform exists to handle.
- Paid vendors: rejected on budget and licensing for a public repository.

## Evidence

Source scale was measured during planning; see PLAN.md section 3.

# ADR 0009 - durable per-user Flat layouts

> Status: Accepted
> Date: 2026-11-29
> Owner role: Application developer
> Applies to: demo

## Context

Flat reports let users reorder columns and filter individual columns. The
first version kept that state only in memory, so a reload or a switch between
reports lost the work. Users also need several named arrangements per report
and an always-reachable clean layout for support and demos.

Writing preferences to Netezza would make the warehouse a UI state store and
requires schema ownership the reporting account should not have. Browser
`localStorage` would not follow the signed-in account across devices and would
not satisfy the per-user isolation requirement. A second SQLite store would
reintroduce the persistence mechanism that ADR 0008 removed.

## Decision

Flat layouts MUST be stored per authenticated user and per report in a
dedicated `diskcache` `FanoutCache` under `NZ_CACHE_PREFERENCES_DISK_PATH`
(`var/cache/mis_preferences` by default). The store MUST be separate from table
snapshots and derived drill caches so dataset refreshes cannot erase user
preferences.

The layout contains column order, per-column filters, sort and whether the
first columns are frozen. The built-in `Default` layout MUST always exist, MUST
NOT be written to disk and MUST NOT be deletable or overwritable. Named layouts
MAY be created, updated, activated, made the report default and deleted. When a
report default is set, opening that report applies it; when none is set, the
last active layout applies. Unknown column keys MUST be ignored when a layout
is applied so a report schema change does not break preferences.

The HTTP API MUST derive the user from the authentication cookie and MUST NOT
accept a user identifier from the request body. Layout input MUST be bounded
and validated (report whitelist, name length, column count, filter count and
length, sort direction).

## Consequences

- Layouts survive restarts, dataset generations and cache refreshes.
- Every report has an independent picker; one user cannot see another user's
  layouts because the effective user code is part of every key.
- The report path does not depend on the preference store: if diskcache is
  unavailable, the dashboard still serves data and applies `Default` locally.
- The store is local to one host/process. Multi-worker deployments need a
  shared, access-controlled preferences service or an affinity decision.
- Diskcache values are not encrypted. Backups, retention and inspection rules
  remain production decisions.

## Current demo implementation

`app/services/flat_preferences.py` owns validation, the active pointer, the
index and the `Default` payload. `app/api/routes/preferences.py` exposes
`GET`, `PUT`, `POST /activate`, `POST /default`, `DELETE /default`, `DELETE`
and `POST /reset`. The browser side is `FlatPreferences` in
`static/grid-mechanics.js`, mounted by the hierarchy drill and every product
view. `FlatColumnTools` reports user changes so the toolbar can mark the active
layout as unsaved; the freeze checkbox controls whether `Code`/`Name` are
pinned or all columns can be dragged.

## Production adaptation

The target environment MUST decide whether layouts follow the directory
identity through persona switching, whether the store is encrypted at rest,
how it is backed up, how long stale layouts are retained, whether support staff
may inspect them and whether write endpoints need additional CSRF or audit
controls.

## Acceptance evidence

- [x] Code reference: `app/services/flat_preferences.py`, `app/api/routes/preferences.py`, `static/grid-mechanics.js`
- [x] Test reference: `tests/test_flat_preferences.py`, `tests/test_flat_export.py`, `tools/visual_check.py`
- [ ] Operational/security review: deployment-specific

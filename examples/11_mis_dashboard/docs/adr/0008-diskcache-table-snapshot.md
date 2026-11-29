# ADR 0008 — diskcache-backed table snapshot

> Status: Accepted
> Date: 2026-11-29
> Owner role: Application developer
> Applies to: demo

## Context

ADR 0003 introduced a durable local snapshot so a restart would not re-read the
large `MIS_*` tables from Netezza. It used a hand-written SQLite store with
staging files, integrity checks, atomic rename and a separate lazy-slice table.
The example already depends on `diskcache` for derived drill payloads, so two
different persistence mechanisms were maintained for the same purpose.

## Decision

The durable table snapshot MUST use `diskcache` instead of an explicit SQLite
database. Netezza remains the only source of record. `CachedMISRepository` keeps
its RAM LRU layer and persists complete generations as keyed values in one
bounded `FanoutCache`. A small `tables:active` pointer is written only after a
generation value is complete, so a crash cannot activate a partial snapshot.
Lazy slices and derived payloads use the same package, with separate key
prefixes or directories.

## Consequences

- One persistence library and one dependency policy instead of two stores.
- No hand-written SQL, file permissions, integrity pragmas or temporary file
  activation in application code.
- `diskcache` controls retention with a size limit and LRU eviction; stale
  generations are also deleted when a new pointer is activated.
- The cache remains local to one process/host; multi-worker coordination is
  still a production decision, as in ADR 0003.

## Current demo implementation

`app/repositories/disk_snapshot.py` implements `DiskSnapshotStore`. The active
pointer is `tables:active`, generation values use `tables:snapshot:<id>` and
lazy slices use `tables:lazy:<id>|...`. `NZ_CACHE_DISK_PATH` selects the table
cache directory (`var/cache/mis_tables` by default); derived payloads keep
`NZ_CACHE_DERIVED_DISK_PATH` (`var/cache/mis_derived`). All synchronous cache
operations run through `asyncio.to_thread`.

## Production adaptation

The target environment MUST decide whether local disk persistence is allowed,
where the directory lives, who can read it and how it is backed up. Diskcache
values are not encrypted and are scoped to a single host/process. A shared or
access-controlled cache MUST replace this store in a multi-worker deployment.

## Acceptance evidence

- [x] Code reference: `app/repositories/disk_snapshot.py`, `app/repositories/cached.py`, `app/core/config.py`
- [x] Test reference: `tests/test_disk_snapshot.py`
- [ ] Operational/security review: deployment-specific

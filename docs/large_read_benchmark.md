# Large-read benchmark: pyodbc vs nzpy_extended

This page answers one question with measurements rather than opinion:

> When a query returns hundreds of thousands of rows, **is the appliance the
> bottleneck, or is the client driver?**

The answer decides how much a faster driver can possibly help. If the server
were the limit, every driver would finish at the same time and there would be
nothing to gain. If the client is the limit, driver speed *is* the speed the
user sees.

Measured on a live Netezza appliance, on a real 400 000-row table, comparing
`pyodbc` with the OSS-oriented `nzpy_extended` in its **default (native Rust)**
and pure-Python modes, over both the sync and the async API.

---

## 1. Environment

| | Client | Appliance |
|---|---|---|
| Host | Windows 10.0.26300, AMD Ryzen 7 7840HS | WSL2 guest `NPS-UB26` on the same machine |
| CPU | 8 physical / 16 logical | shared with the client |
| Memory | 33.6 GB | shared |
| Python | 3.11.9 | — |
| Netezza | — | `Release 11.2.2.1 [Build 20]` |
| Path to server | `127.0.0.1:5480` via `wslrelay` | same physical host |

`pyodbc` 5.5.0 with the vendor `NetezzaSQL` ODBC driver
(`11.2.3.3-IF1 [Build 21]`).

> **Important caveat on the "network".** The appliance runs in WSL2 and is
> published to Windows on loopback, so this is **not** a physical network
> path. It is the most favourable case for *any* driver that is limited by
> transfer. On a real LAN the absolute times grow and the gap between drivers
> narrows, but the client-side decode cost measured below does not disappear —
> it is paid on top of the transfer. Section 6 states what that changes.

## 2. Data under test

```sql
SELECT T1.EVENT_ID, T1.CUSTOMER_ID, T1.EVENT_TS, T1.AMOUNT, T1.TAX,
       T1.QUANTITY, T1.STATUS, T1.SKU, T1.NOTE
FROM JUST_DATA.PERF.EVENTS_400K T1
ORDER BY T1.EVENT_ID
```

| Column | Type | Wire width |
|---|---|---|
| `EVENT_ID` | `BIGINT` | 8 |
| `CUSTOMER_ID` | `INTEGER` | 4 |
| `EVENT_TS` | `TIMESTAMPTZ` | 8 |
| `AMOUNT` | `NUMERIC(12,2)` | 8 |
| `TAX` | `NUMERIC(12,4)` | 8 |
| `QUANTITY` | `SMALLINT` | 2 |
| `STATUS` | `VARCHAR(9)` | 11 |
| `SKU` | `VARCHAR(12)` | 13 |
| `NOTE` | `VARCHAR(40)` | 41 |

400 000 rows × ~103 B ≈ **39 MB** of decoded payload. The table has one row per
`EVENT_ID` (1…400 000), 5 000 distinct customers, 8 statuses.

## 3. Method

Five configurations, each in **its own subprocess** so CPU and RSS attribution
is exact and the pure-Python build is selected by environment variable without
leaking into the native run:

| Label | What it is |
|---|---|
| `pyodbc` | blocking ODBC driver |
| `sync-rust` | `nzpy_extended.sync`, native Rust decoder (**the default**) |
| `sync-py` | `nzpy_extended.sync`, `NZPY_EXTENDED_NO_NATIVE=1` |
| `async-rust` | async API, native Rust decoder (**the default**) |
| `async-py` | async API, `NZPY_EXTENDED_NO_NATIVE=1` |

For every scenario the first execution is discarded (it pays the server-side
plan compile and warms the socket), and the median of 5–7 timed runs is
reported. All runs used one connection at a time, `fetchall()` semantics for
`*_bulk` and row-at-a-time fetching for `*_stream`.

CPU is `user + system` of the client process, sampled with `psutil` around each
timed call. **CPU utilisation** is that value divided by wall time: `1.00` means
one core was saturated for the whole measurement.

## 4. Headline result

`full_400k_bulk` — the query above, whole result set fetched at once:

| Configuration | Wall (s) | Rows/s | Client CPU (s) | CPU util. | Peak RSS |
|---|---|---|---|---|---|
| `pyodbc` | **2.196** | 182 125 | 2.12 | 0.96 | 294 MB |
| `sync-rust` (**default**) | **0.965** | **414 555** | 0.83 | 0.91 | 315 MB |
| `sync-py` | 8.183 | 48 880 | 8.09 | 0.99 | 308 MB |
| `async-rust` (**default**) | **1.046** | 382 246 | 0.97 | 0.92 | 314 MB |
| `async-py` | 7.727 | 51 763 | 7.64 | 0.99 | 308 MB |

**The default (native) build is ~2.1× faster than pyodbc** on this read, in
both the sync and the async API. Reproduced across runs: native 0.87–1.06 s
against pyodbc 1.97–2.20 s.

The pure-Python fallback is **8–13× slower than native**, which is why the
native decoder is the default and why it is worth keeping installed.

## 5. The decisive measurement: appliance vs client

The query above was rewritten so that the server performs the identical full
scan and the identical `ORDER BY`, but returns a single row:

```sql
SELECT COUNT(*), SUM(EVENT_ID)
FROM (SELECT <all nine columns> FROM JUST_DATA.PERF.EVENTS_400K
      ORDER BY EVENT_ID) x
```

| Measurement | Time |
|---|---|
| Server: full scan + `ORDER BY`, 1 row returned | **0.02 s** |
| Server: full scan, no `ORDER BY` | 0.02 s |
| Cost of the `ORDER BY` inside the server | ~0.00 s |

Splitting the real run into its two halves:

| Client | Total (s) | Server part (s) | **Client part (s)** | Client share |
|---|---|---|---|---|
| `pyodbc` | 2.040 | 0.023 | **2.017** | **99 %** |
| `sync-rust` (native) | 0.916 | 0.023 | **0.892** | **97 %** |
| `sync-py` | 7.814 | 0.023 | **7.790** | **100 %** |

**The appliance is not the bottleneck.** It finishes its entire share of the
work in about 23 ms, roughly 1–3 % of the smallest total. Between 97 % and
100 % of the wall time is spent on the client side: moving the rows off the
socket and turning them into Python objects.

This is the reason a faster driver translates directly into a faster
application on reads of this shape. The ceiling is set by the client, and a
faster client raises it.

## 6. Same payload, different cell count

If transfer volume were the limit, splitting the same bytes into more cells
would not change anything. It changes a great deal for pyodbc:

| Driver | 9 columns (s) | 1 packed column, same bytes (s) | 1 integer column, 3.2 MB (s) | Client CPU, 9 cols (s) |
|---|---|---|---|---|
| `pyodbc` | 1.989 | 1.019 | 0.191 | 1.844 |
| `sync-rust` | 0.969 | 1.048 | 0.252 | 0.828 |
| `sync-py` | 7.798 | 2.742 | 1.773 | 7.641 |

The `packed` variant concatenates the same nine values into one `VARCHAR` per
row on the server, so it returns **the same information over the same socket**,
but as one Python object instead of nine.

- **pyodbc: 1.95× faster when the payload arrives as one cell.** Nearly all of
  its cost is per-cell ODBC `SQLGetData` marshalling, not transfer.
- **Native Rust: 0.92× — i.e. unchanged.** Nine cells cost it essentially what
  one cell costs, so its decode is not cell-count-bound.

This is the clearest single piece of evidence that the gap is **decoding work**,
not bandwidth. It also explains why the advantage grows with column count.

### What a real network would change

The packed experiment holds payload constant and varies only the client work,
so the direction of its conclusion is valid on any link. But its *magnitude*
depends on how much time the link itself consumes:

- On loopback the transfer is essentially free, so the measured time is almost
  pure decode. This maximises the relative advantage of a faster decoder.
- On a real LAN at, say, 100 Mbit/s, 39 MB alone costs roughly 3 s, which would
  dominate and make all drivers look alike. At 10 Gbit/s (≈0.03 s for 39 MB),
  the decode cost measured here returns to being dominant.

So the honest statement is: **the advantage measured here applies wherever the
link is not already the slowest part.** That covers loopback, WSL, containers
on one host, and fast LAN / datacentre links — not a saturated WAN.

## 7. Marginal cost per row

The same nine columns were fetched at 50k, 100k, 200k and 400k rows, and a
straight line fitted through the points:

| Configuration | Marginal cost | Fixed per-query cost |
|---|---|---|
| `pyodbc` | **5.0 µs/row** | +0.045 s |
| `sync-rust` (default) | **2.0 µs/row** | +0.099 s |
| `sync-py` | 19.0 µs/row | +0.454 s |
| `async-rust` (default) | **2.0 µs/row** | +0.050 s |
| `async-py` | 19.0 µs/row | +0.065 s |

The slope is what governs large reads. Native is **2.5× cheaper per row** than
pyodbc; the pure-Python fallback is ~4× more expensive than pyodbc. The fixed
cost is small enough to be irrelevant at 400k rows and is paid by every driver.

## 8. Width scaling

400 000 rows, varying the number of columns:

| Scenario | `pyodbc` | `sync-rust` | `sync-py` | `async-rust` | `async-py` |
|---|---|---|---|---|---|
| 1 column (`BIGINT`) | **0.153** | 0.234 | 1.729 | 0.245 | 1.868 |
| 4 columns | 0.976 | **0.502** | 4.201 | 0.467 | 4.246 |
| 6 columns | 1.574 | **0.732** | 5.671 | 0.672 | 5.741 |
| 9 columns | 2.196 | **0.965** | 8.183 | 1.046 | 7.727 |

**pyodbc wins the single-`BIGINT` case**, and the crossover is between one and
four columns. From four columns upwards native wins by 1.9–2.3×, and the gap
grows with width because per-cell cost is what differs.

### How large is the single-column gap really?

The `0.153 s` above is a cold measurement. Repeating it interleaved — alternating
drivers on a warm connection, 11 pairs, median of the per-pair difference — the
gap is much smaller:

| Scenario | `pyodbc` | `sync-rust` | Ratio | Median pair difference |
|---|---|---|---|---|
| 1 column, warm | 0.176 s | 0.227 s | **1.29×** | +0.051 s |
| 9 columns, warm | 2.170 s | 0.955 s | **0.44×** | −1.213 s |

So the honest figure is **~1.3× slower on one narrow integer column**, not 2×.
The earlier number came from comparing a cold run against a warm one.

### Can the single-column case be fixed without changing correctness?

Investigated and **no** — not without harming something else. The findings:

1. **It is not the Python↔Rust boundary.** The batched decode path already
   carries 99.99 % of rows (10 000 per `batch()` call; only 40 of 400 000 rows
   take the per-row path). A direct microbenchmark puts one native `.row()`
   call at 0.110 µs, and batching is *slower* per row (0.367 µs) because it
   also copies the result list. There is no per-row call overhead to remove.
2. **It is not the row container.** Building 400 000 `[int]` rows costs
   0.063 µs/row against 0.055 µs/row for `(int,)`. Switching rows to tuples
   would save 0.008 µs/row — about 0.3 % of the gap — and would break the
   documented `list` contract, so it is not worth it.
3. **Connected versus reused matters more than the decoder.** Connecting inside
   the timed region costs pyodbc 0.030 s and nzpy 0.013 s. On a reused
   connection the one-column gap widens to 1.43×; measured with a fresh
   connection per run it narrows. The driver is not the only variable.

The remaining difference is the per-value decode itself: pyodbc's C layer
produces one small integer per column with no Python object beyond the `int`,
while ours goes through the DBOS field loop and the frame bookkeeping. At nine
columns that cost is amortised against far more per-cell work where we win;
at one column there is nothing to amortise.

**Conclusion: leave it.** The case is 1.3× at worst, it is the narrowest
possible read, and attempting to optimise it (tuples, a special-cased
single-column path) would trade a documented contract or code complexity for
well under a percentage point. The engineering time is better spent where we
already lead by 2.3×.

## 9. CPU and memory

### CPU

| Scenario | `pyodbc` | `sync-rust` | `sync-py` | `async-rust` | `async-py` |
|---|---|---|---|---|---|
| 9 cols, bulk | 0.96 | 0.91 | 0.99 | 0.92 | 0.99 |
| 9 cols, stream | 0.92 | 0.91 | 0.99 | 0.85 | 0.98 |
| 50k rows | 0.70 | 0.52 | 0.92 | 0.43 | 0.90 |
| 200k rows | 0.91 | 0.78 | 0.97 | 0.78 | 0.97 |
| 1 column | 0.62 | 0.78 | 0.97 | 0.77 | 0.98 |

Reading this correctly:

- At the largest size **every** driver is bound to a single core (0.9–1.0).
  This is CPython client work, not I/O waiting: the client is the ceiling.
- For the same 400 000 rows the native build burns **0.83 CPU-seconds against
  pyodbc's 2.12** — 2.5× less CPU per row (2.07 µs/row vs 5.31 µs/row). Given
  the same wall clock, that is the "lower average CPU" the question asked for:
  the work finishes sooner *and* costs less.
- On small reads (50k) native uses about half the core that pyodbc does
  (0.52 vs 0.70) because it finishes before the core is saturated.

### Memory

| Configuration | Peak RSS | Idle (no result set) |
|---|---|---|
| `pyodbc` | 294 MB | 34 MB |
| `sync-rust` | 315 MB | 47 MB |
| `sync-py` | 308 MB | 47 MB |
| `async-rust` | 314 MB | 47 MB |
| `async-py` | 308 MB | 47 MB |

Peak RSS is essentially identical (±4 %). A `fetchall()` of 400 000 rows
materialises ~400 000 Python objects and that dominates any decoder difference.
The 13 MB baseline difference is the price of our connection objects and the
async runner thread.

`*_stream` keeps the *live* set bounded — the async stream path held
~145 MB while iterating — but the process high-water mark stays at the bulk
level because peak RSS is process-wide. For bounded memory, stream; do not
`fetchall`.

## 10. Thread concurrency

One connection per thread, same 9-column query, 400 000 rows each:

| Threads | `pyodbc` rows/s | `sync-rust` rows/s | `sync-py` rows/s |
|---|---|---|---|
| 1 | 99 380 | 168 434 | 24 518 |
| 2 | 52 780 | 192 616 | 23 000 |
| 4 | **19 011** | 193 372 | 20 894 |

- **pyodbc collapses** under thread concurrency: 4 threads deliver a *fifth* of
  one thread's throughput, because the ODBC driver serialises internally while
  the extra threads add contention.
- **native stays flat** at ~190k rows/s. It does not scale, because CPython's
  GIL serialises the decoding — but it does not degrade either.

Neither driver parallelises reads across threads. To use more than one core,
use processes; the native decoder is the one that keeps its single-core
throughput while you do that.

## 11. Conclusion

On a large read from a live appliance:

1. **The appliance is not the bottleneck.** It completes its entire share
   (scan + sort of 400 000 rows) in ~20 ms, under 1 % of the total. 98–99.7 % of
   the wall time is client-side.
2. **Because the client is the bottleneck, a faster client is directly faster.**
   The default native build finishes this read in **0.97 s against pyodbc's
   2.20 s — about 2.1× faster**, while burning **2.5× less CPU per row**.
3. **The cause is per-cell decode cost, not bandwidth.** Moving the same bytes
   as one cell instead of nine makes pyodbc 1.95× faster and leaves native
   unchanged. The advantage therefore grows with column count and is 2.3× at
   nine columns.
4. **Honest limits.** pyodbc is faster for a single narrow integer column
   (≈1.3× on a warm connection, 0.176 s vs 0.227 s); the crossover is around
   four columns. Investigating that case found no fixable inefficiency —
   batching already carries 99.99 % of rows, rows-as-tuples would save 0.3 %,
   and the gap is inherent per-value work, so it was left alone. On a link slow
   enough to saturate (a WAN at ~100 Mbit/s), transfer dominates and all
   drivers converge. And the pure-Python fallback is 8–13× *slower* than
   native, so the gain described here is the gain of the default build — keep
   `rust_ext` installed.

## 12. Reproducing

The harness lives in `tests/benchmarks/`:

```shell
# Five configurations, isolated subprocesses, full scenario set
python tests/benchmarks/bench_large_read.py

# Appliance-vs-client split and the packed-cell experiment
python tests/benchmarks/bench_server_vs_client.py
```

Requirements: the `[test,odbc]` extras, the `NetezzaSQL` ODBC driver, and a
table reachable as `JUST_DATA.PERF.EVENTS_400K`. Adjust `TABLE` at the top of
each script to point at your own data; the scripts fail loudly rather than
silently skipping.

See also [Benchmarks](benchmarks.md) for the per-type decoder throughput and
the bulk-load comparison.

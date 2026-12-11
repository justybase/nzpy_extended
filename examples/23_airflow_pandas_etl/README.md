# Banking Product Profitability ETL — Airflow + pandas + Netezza

This example is a small, runnable ETL project for a retail bank. It combines a
two-sheet **XLSX** reference workbook with a daily **CSV** transaction extract,
transforms the data with **pandas**, and publishes a product dimension, a
transaction fact and a daily product mart to **IBM Netezza** using
[`nzpy_extended`](../../README.md). **Apache Airflow 3.4** orchestrates the flow.

The example is intentionally compact, but it keeps the boundaries that matter in
a real pipeline: source files are replayable, data quality has a quarantine
path, staging is separate from publishing, and the final load is verified from
the database.

If you want a much smaller starter example — one CSV, three tasks, one target
table and no Docker — see
[`examples/24_airflow_pandas_simple`](../24_airflow_pandas_simple/README.md).

## Business scenario

The bank wants a daily view of product activity and revenue:

* which products generated transaction volume and fees;
* how much net flow (credits minus debits) each product produced;
* how an indicative daily interest accrual looks per product and channel.

The reference workbook contains the product catalog and FX rates. The CSV is a
daily transaction extract. The pipeline converts every amount to PLN, enriches
transactions with product attributes, computes fee and interest metrics, and
aggregates them by day, product and channel.

## Architecture

```text
 data/raw/reference/bank_reference.xlsx       data/raw/transactions/transactions_2026-11.csv
                  │                                               │
                  │ xlspy.read_dataframe                          │ pandas.read_csv
                  ▼                                               ▼
        extract_reference_xlsx                         extract_transactions_csv
                  │                                               │
                  └──────────────────────┬────────────────────────┘
                                         ▼
                              transform_banking_data
                         clean → validate → enrich → aggregate
                              │                       │
                              │                       └── rejected_transactions.csv
                              ▼
                         load_to_netezza
                    temp staging tables + transaction
                              │
                              ▼
                         verify_load
                  COUNT/SUM read-back versus pandas metrics
```

### Airflow tasks

| Task | What it does | Output |
|---|---|---|
| `extract_reference_xlsx` | Reads the `PRODUCTS` and `FX_RATES` sheets with xlspy | `products.csv`, `fx_rates.csv` |
| `extract_transactions_csv` | Reads the transaction CSV with pandas | `transactions.csv` |
| `transform_banking_data` | Cleans, validates, joins, calculates, aggregates | `dim_bank_product.csv`, `fact_bank_transaction.csv`, `mart_product_daily.csv`, `rejected_transactions.csv`, `metrics.json` |
| `load_to_netezza` | Bulk-loads staging tables and publishes in one transaction | Netezza target tables |
| `verify_load` | Re-reads counts and sums from Netezza | Verification result in the task log/XCom |

XCom carries only small dictionaries: counts, paths and metrics. DataFrames are
never sent through XCom. Each task reads its inputs from
`data/work/<run_id>/`, which makes retries and manual inspection much easier.

## Project layout

```text
examples/23_airflow_pandas_etl/
├── README.md
├── requirements.txt              # pandas, xlspy, nzpy-extended
├── requirements-dev.txt          # + pytest
├── .env.example
├── Dockerfile                    # Airflow 3.4 image + example dependencies
├── docker-compose.yaml           # local Airflow cluster
├── dags/
│   ├── banking_etl_dag.py        # Airflow 3.4 TaskFlow DAG
│   └── bank_etl/
│       ├── config.py             # NZ_* settings, paths, run IDs
│       ├── extract.py            # xlspy + pandas source readers
│       ├── transform.py          # validation, enrichment, aggregation
│       ├── load.py               # staging, publish, verification
│       ├── pipeline.py           # functions shared by DAG and CLI
│       └── sample_data.py        # deterministic XLSX/CSV generator
├── scripts/
│   ├── generate_sample_data.py
│   └── run_pipeline.py           # local runner, with optional --load
├── data/
│   ├── raw/reference/bank_reference.xlsx
│   ├── raw/transactions/transactions_2026-11.csv
│   └── work/                     # per-run artefacts (ignored by git)
└── tests/
    ├── conftest.py
    ├── test_transform.py
    ├── test_sample_data.py
    ├── test_pipeline.py
    └── test_load.py
```

## Source data

### XLSX: `data/raw/reference/bank_reference.xlsx`

The workbook is read with `xlspy.read_dataframe(..., sheet_name=None)`, so both
sheets are loaded in one call.

**`PRODUCTS`**

| Column | Meaning |
|---|---|
| `product_code` | Product identifier, for example `LOAN_MORTGAGE` |
| `product_name` | Human-readable name |
| `segment` | `RETAIL` or `SME` |
| `fee_bps` | Transaction fee in basis points (100 = 1%) |
| `interest_rate_pct` | Annual interest rate used for the indicative accrual |
| `is_active` | Inactive products are kept in the dimension but rejected in facts |

**`FX_RATES`**

| Column | Meaning |
|---|---|
| `currency` | ISO currency code |
| `rate_to_pln` | Rate used to convert the amount to PLN; PLN must be `1.0` |

### CSV: `data/raw/transactions/transactions_2026-11.csv`

| Column | Meaning |
|---|---|
| `transaction_id` | Unique transaction identifier |
| `booking_date` | Booking date (`YYYY-MM-DD`) |
| `account_id` | Account identifier |
| `customer_id` | Customer identifier |
| `product_code` | Product reference |
| `amount` | Positive transaction amount in the source currency |
| `currency` | ISO currency code (must exist in `FX_RATES`) |
| `dr_cr` | `D` for debit or `C` for credit |
| `channel` | `ONLINE`, `MOBILE`, `BRANCH`, `ATM` or `CALL_CENTER` |
| `branch_id` | Optional branch identifier; `NULL` for digital channels |

The generator deliberately adds **14 invalid rows** to the 2,400 valid ones:

* 4 duplicate transaction IDs (the latest record wins);
* 1 unknown product and 1 inactive product;
* 2 negative amounts;
* 2 unsupported currencies (`JPY`, `SEK`);
* 1 missing channel, 1 invalid date, 1 missing transaction ID and
  1 missing customer ID.

This makes the quarantine path visible without hiding the normal happy path.
The generated files are deterministic with the default seed `42`. The 14
anomalies are a fixed count, so a very small `--rows` batch can exceed the 5%
quality gate; set `ETL_MAX_REJECT_RATE=1` when experimenting with tiny files.

## Transformation rules

The transform step is pure pandas and has no Airflow or database dependency.

1. **Normalise** column names, whitespace, product codes, currencies and
   channels.
2. **Validate reference data** loudly: duplicate products, duplicate FX rates,
   missing values, non-positive FX rates and a missing PLN rate are fatal.
3. **Validate transactions** and attach a `rejection_reason` to every invalid
   row. A row is rejected when:
   * a required identifier is missing;
   * `booking_date` cannot be parsed;
   * `amount` is missing, non-numeric or not positive;
   * `dr_cr` is not `D` or `C`;
   * the product is unknown or inactive;
   * the currency has no FX rate;
   * the channel is missing or unsupported;
   * the transaction ID duplicates an earlier row (the latest booking wins).
4. **Quarantine** rejected rows in `rejected_transactions.csv`; do not silently
   drop them.
5. **Enrich** valid rows with the product name, segment, fee and interest rate,
   and the FX rate.
6. **Calculate**:
   ```text
   amount_pln          = amount * rate_to_pln
   signed_amount_pln   =  amount_pln  when dr_cr = C
                         -amount_pln  when dr_cr = D
   fee_pln             = amount_pln * fee_bps / 10000
   interest_pln        = amount_pln * interest_rate_pct / 100 / 365
   ```
7. **Aggregate** the mart by `booking_date`, `product_code` and `channel`.
8. **Apply the quality gate**: the task fails when the rejection rate exceeds
   `ETL_MAX_REJECT_RATE` (default `0.05`, i.e. 5%) or when no valid rows remain.

With the sample data, the expected dry-run metrics are:

```text
source rows:          2414
valid rows:           2400
rejected rows:           14 (0.6%)
fact rows:            2400
mart rows:              796
volume PLN:      145,343,207.99
fee revenue PLN:    1,088,974.27
interest revenue:      25,255.85
```

## Netezza target model

The loader creates the schema if needed and creates the target tables on the
first run.

### `DIM_BANK_PRODUCT`

One row per product, full refresh.

```sql
product_code, product_name, segment, fee_bps, interest_rate_pct, is_active,
loaded_at
```

### `FACT_BANK_TRANSACTION`

One row per valid transaction, full refresh in this example.

```sql
transaction_id, booking_date, account_id, customer_id, product_code, channel,
branch_id, currency, amount, amount_pln, signed_amount_pln, fee_pln,
interest_pln, load_run_id, loaded_at
```

### `MART_PRODUCT_DAILY`

Aggregated result used by reporting.

```sql
booking_date, product_code, channel, transaction_count, volume_pln,
net_volume_pln, fee_revenue_pln, interest_revenue_pln, load_run_id, loaded_at
```

### How the load works

`load_to_netezza` uses the synchronous driver (`nzpy_extended.sync`) and follows
this sequence:

1. **Stage** each DataFrame with `connection.load_data(...,
   temporary=True)`. This uses Netezza's external-table protocol and keeps the
   staging tables session-local.
2. **Publish** all three tables inside `connection.transaction()`: `DELETE`
   from each target, then `INSERT ... SELECT` from staging.
3. **Verify** with `COUNT(*)` and `SUM(...)` queries filtered by `load_run_id`,
   comparing the database result with the pandas metrics.

The full refresh is deliberate: it makes repeated DAG runs idempotent and keeps
the example easy to reason about. For production, replace the `DELETE` +
`INSERT` block with an incremental `MERGE` or a date-partition swap; see
[Production notes](#production-notes).

## Running the example

### Option 1 — local runner without Airflow

This is the quickest way to inspect the logic and the generated artefacts. It
runs as a dry run by default; `--load` publishes to Netezza.

```bash
cd examples/23_airflow_pandas_etl

python -m venv .venv
# Windows PowerShell:
#   .venv\Scripts\Activate.ps1
# Linux/macOS:
#   source .venv/bin/activate

python -m pip install -r requirements-dev.txt

python scripts/generate_sample_data.py
python scripts/run_pipeline.py
```

The runner writes a timestamped directory under `data/work/`. Inspect:

```text
data/work/<run_id>/
├── products.csv
├── fx_rates.csv
├── transactions.csv
├── dim_bank_product.csv
├── fact_bank_transaction.csv
├── mart_product_daily.csv
├── rejected_transactions.csv
└── metrics.json
```

To publish the same run to Netezza, configure the connection and add `--load`:

```bash
export NZ_HOST=127.0.0.1
export NZ_PORT=5480
export NZ_DATABASE=JUST_DATA
export NZ_USER=admin
export NZ_PASSWORD=password
export NZ_SCHEMA=PUBLIC

python scripts/run_pipeline.py --load
```

Native PowerShell (the local runner works on Windows; Airflow itself does not):

```powershell
$env:NZ_HOST = "127.0.0.1"
$env:NZ_PORT = "5480"
$env:NZ_DATABASE = "JUST_DATA"
$env:NZ_USER = "admin"
$env:NZ_PASSWORD = "password"
$env:NZ_SCHEMA = "PUBLIC"

python scripts/run_pipeline.py --load
```

If you are working inside this repository and want to use the local driver
checkout instead of the PyPI package:

```bash
python -m pip install -e ../..
```

### Option 2 — local Airflow 3.4

Airflow 3.4 is supported on POSIX systems. On Windows, use WSL2 or the Docker
Compose option below; `airflow standalone` is not supported natively. Airflow
3.4 supports Python 3.11-3.14 (not 3.15).

For a step-by-step WSL2 setup, including how WSL reaches a Netezza instance on
the Windows host, see the Windows section in
[`examples/24_airflow_pandas_simple`](../24_airflow_pandas_simple/README.md#windows-1011-wsl2).
The commands are the same; use this example's directory and `requirements.txt`,
and unpause `banking_product_profitability_etl` in step 7.

Airflow has many dependencies; use a separate virtual environment.

```bash
cd examples/23_airflow_pandas_etl

python -m venv .venv-airflow
# activate the environment first

# Replace 3.12 with your Python minor version (3.11-3.14; 3.15 is not supported).
python -m pip install "apache-airflow==3.4.0" \
  --constraint "https://raw.githubusercontent.com/apache/airflow/constraints-3.4.0/constraints-3.12.txt"
python -m pip install -r requirements.txt

export AIRFLOW_HOME="$PWD/.airflow"
export AIRFLOW__CORE__DAGS_FOLDER="$PWD/dags"
export ETL_DATA_DIR="$PWD/data"

# Optional: configure Netezza now, or later in the shell that starts Airflow.
export NZ_HOST=127.0.0.1
export NZ_PORT=5480
export NZ_DATABASE=JUST_DATA
export NZ_USER=admin
export NZ_PASSWORD=password
export NZ_SCHEMA=PUBLIC

airflow standalone
```

Open <http://localhost:8080>. Airflow creates an admin user; the credentials are
printed in the `airflow standalone` output. Unpause
`banking_product_profitability_etl` and trigger a run. The DAG is paused at
creation by default.

Without the Netezza variables, the first three tasks still work; the load task
will fail with a clear configuration error. That is useful for checking the
extract/transform path before a database is available.

### Option 3 — Docker Compose (Airflow + dependencies)

The compose file builds a small image on top of `apache/airflow:3.4.0` with
`pandas`, `xlspy` and `nzpy-extended`, and mounts the example data directory.

On Windows, install Docker Desktop with the WSL2 backend and enable WSL
integration for your Ubuntu distribution (Settings → Resources → WSL
Integration). `docker compose` then works from PowerShell or from the Ubuntu
shell. The default `NZ_HOST=host.docker.internal` reaches a Netezza instance
running on the Windows host; if Netezza runs elsewhere, set its reachable
hostname/IP in `.env`.

```bash
cd examples/23_airflow_pandas_etl
cp .env.example .env
# edit .env: NZ_HOST, NZ_DATABASE, NZ_USER, NZ_PASSWORD

docker compose build
docker compose up airflow-init
docker compose up -d
```

On Linux or WSL, set `AIRFLOW_UID=$(id -u)` in `.env` before building so the
mounted `dags`, `logs` and `data` directories are writable by the Airflow user.
This matters especially when the example lives on the WSL filesystem rather
than under `/mnt/c` or `/mnt/d`.

Open <http://localhost:8080> (`airflow` / `airflow` by default), unpause the DAG
and trigger it. Logs are in `./logs/`; per-run artefacts are in `./data/work/`.

To reach a Netezza appliance running on the Docker host, keep
`NZ_HOST=host.docker.internal`. The compose file adds
`host.docker.internal:host-gateway`, which also works on Linux. Use a reachable
hostname/IP if Netezza is elsewhere.

Docker overrides `ETL_DATA_DIR` with `/opt/airflow/data`. If you set
`ETL_TRANSACTIONS_CSV` or `ETL_REFERENCE_XLSX` in `.env`, use paths inside the
container, for example
`/opt/airflow/data/raw/transactions/transactions_2026-11.csv`.

Stop the cluster and remove its metadata:

```bash
docker compose down -v
```

The Docker setup is for local development only. It is not a production
deployment recipe.

## Configuration

| Variable | Required | Default | Purpose |
|---|---|---|---|
| `NZ_HOST` | for load | — | Netezza host |
| `NZ_PORT` | no | `5480` | Netezza port |
| `NZ_DATABASE` | for load | — | Database name |
| `NZ_USER` | for load | — | Database user |
| `NZ_PASSWORD` | for load | — | Database password |
| `NZ_SCHEMA` | no | `PUBLIC` | Target schema; created if missing |
| `NZ_SSL` | no | `false` | Enable SSL for the driver |
| `NZ_CONNECT_TIMEOUT` | no | `15` | Connect timeout in seconds |
| `NZ_COMMAND_TIMEOUT` | no | — | Optional command timeout in seconds |
| `ETL_DATA_DIR` | no | `./data` relative to the example | Raw/work data root |
| `ETL_MAX_REJECT_RATE` | no | `0.05` | Maximum accepted rejection fraction |
| `ETL_TRANSACTIONS_CSV` | no | newest `transactions_*.csv` | Explicit transaction file |
| `ETL_REFERENCE_XLSX` | no | `data/raw/reference/bank_reference.xlsx` | Explicit reference workbook |

The local Python scripts do **not** load `.env` automatically. Export the
variables in your shell, or use the Docker Compose path where they are injected
into the containers. The `run_pipeline.py --data-dir` option sets
`ETL_DATA_DIR` for that run.

In production, do not keep database passwords in environment files. Use an
Airflow Connection or a secrets backend and map the credentials into the
process environment, or pass a `NetezzaSettings` object built from the
connection into the ETL functions.

## Tests

The tests are database-free and do not require Airflow:

```bash
python -m pytest tests -q
```

They cover:

* deterministic sample generation and the presence of the intentional anomalies;
* XLSX/CSV round-tripping with xlspy and pandas;
* enrichment calculations (FX, sign, fee, interest);
* duplicate handling and quarantine reasons;
* the rejection-rate quality gate;
* reference-data duplicate validation;
* writing curated artifacts and `metrics.json`;
* an end-to-end dry run through `pipeline.run_all()`;
* the Netezza verification comparison, using a fake connection.

Static syntax check:

```bash
python -m compileall dags scripts
```

When Airflow is installed, validate DAG parsing with:

```bash
airflow dags list-import-errors
airflow dags list | grep banking_product_profitability_etl
```

## Production notes

This example deliberately uses a full refresh and local files. For a production
pipeline, consider:

* **Incremental loading** — use `MERGE` on `transaction_id`, or delete and
  insert only the affected `booking_date` range. Full refresh on a large fact
  table is expensive.
* **Schema migrations** — `ensure_target_tables` creates tables but does not
  evolve existing schemas. Use a migration tool or an explicit deployment step.
* **Money precision** — pandas calculations use floats and round to 2 decimal
  places for readability. For accounting-grade numbers, use `Decimal` or
  integer minor units and validate rounding explicitly.
* **Airflow Connections** — put Netezza credentials in an Airflow Connection
  and read them with the Airflow SDK or a custom hook; use a secrets backend
  rather than plain environment variables.
* **Data retention and PII** — `customer_id` and `account_id` are synthetic
  here. In a real bank, classify them, restrict access, and define retention.
* **Observability** — keep the quality metrics (`source_rows`, `rejected_rows`,
  `reject_rate`, revenue totals) and emit them to your monitoring system.
* **Concurrency** — the DAG uses `max_active_runs=1` because the sample performs
  a full refresh. An incremental design can allow safe parallelism by partition.
* **Idempotency** — `load_run_id` and `loaded_at` make a load auditable, but they
  do not replace a proper incremental key strategy.

## Troubleshooting

**`No transactions_*.csv files`** — run
`python scripts/generate_sample_data.py` or pass `ETL_TRANSACTIONS_CSV` /
`--csv`.

**`ModuleNotFoundError: bank_etl`** — the `dags/` directory must be on
`sys.path`. Airflow adds the DAG folder automatically; the local scripts add it
explicitly. In Docker, check that `./dags` is mounted at
`/opt/airflow/dags`.

**Netezza connection refused / timeout** — verify `NZ_HOST`, `NZ_PORT`,
network access and credentials. From Docker, use `host.docker.internal` for a
database on the host; from a local shell, `127.0.0.1` is usually correct.

**`load_data` fails mid-stream** — the driver closes the connection after an
aborted external-table stream and reports the row/column that failed. Inspect
`rejected_transactions.csv` and the task log, then retry; the next run creates a
new session.

**Permission denied creating the schema** — set `NZ_SCHEMA` to an existing
schema or ask the database administrator for `CREATE SCHEMA` rights.

**Airflow 2.x import error** — this DAG targets Airflow 3.4 and uses
`airflow.sdk`. For Airflow 2.x, change the imports to the 2.x TaskFlow API and
adapt the Docker image tag.

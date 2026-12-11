# Simple Sales ETL — Airflow + pandas + Netezza

This is the smallest Airflow/Netezza example in the repository: a 12-row CSV is
cleaned with pandas and loaded into one Netezza table with `nzpy_extended`.

It is intentionally much simpler than
[`examples/23_airflow_pandas_etl`](../23_airflow_pandas_etl/README.md): no XLSX,
no FX conversion, no staging tables and no Docker. One DAG, three tasks and one
target table.

## Flow

```text
data/sales.csv
      │
      │ extract_sales (pandas.read_csv)
      ▼
data/work/sales_extracted.csv
      │
      │ transform_sales (clean, deduplicate, amount_pln = quantity * unit_price)
      ▼
data/work/sales_clean.csv
      │
      │ load_to_netezza (nzpy_extended.load_data)
      ▼
Netezza: <NZ_SCHEMA>.SIMPLE_SALES
```

Airflow tasks:

| Task | Purpose |
|---|---|
| `extract_sales` | Reads the CSV and writes a normalised extract |
| `transform_sales` | Removes duplicate/invalid rows and calculates `amount_pln` |
| `load_to_netezza` | Replaces `SIMPLE_SALES` with the cleaned rows |

XCom carries only the paths between the three tasks. The DataFrames stay on
disk, so a failed task can be retried without serialising data through Airflow.

## Files

```text
examples/24_airflow_pandas_simple/
├── README.md
├── requirements.txt
├── requirements-dev.txt
├── .env.example
├── data/
│   ├── sales.csv                 # 12 source rows
│   └── work/                     # generated extract/clean files
├── dags/
│   ├── simple_etl_lib.py         # pandas + Netezza functions
│   └── simple_sales_etl.py       # Airflow 3.4 DAG
├── scripts/
│   └── run_local.py              # run the same logic without Airflow
└── tests/
    ├── conftest.py
    └── test_simple_etl.py
```

## Input data

`data/sales.csv`:

```csv
sale_id,sale_date,product,quantity,unit_price
S001,2026-11-01,Widget A,2,19.99
...
S001,2026-11-01,Widget A,2,21.99
S012,2026-11-06,Gadget Y,0,10.00
```

The transform deliberately demonstrates two rules:

* the second `S001` row is a newer version of the first one; the later row wins
  and the amount becomes `2 * 21.99 = 43.98`;
* `S012` has `quantity = 0` and is removed.

Expected result: **12 source rows → 10 clean rows**.

### Target table

The loader lets `load_data` create the table on the first run:

```sql
-- created automatically by load_data(create_if_missing=True)
CREATE TABLE <NZ_SCHEMA>.SIMPLE_SALES (
    sale_id     VARCHAR(20),
    sale_date   DATE,
    product     VARCHAR(80),
    quantity    SMALLINT,
    unit_price  NUMERIC(12,2),
    amount_pln  NUMERIC(14,2)
)
```

Check it after a load:

```sql
SELECT COUNT(*), SUM(amount_pln) FROM <NZ_SCHEMA>.SIMPLE_SALES;
```

## Run locally without Airflow

This is useful for checking pandas logic and the CSV output:

```bash
cd examples/24_airflow_pandas_simple
python -m pip install -r requirements.txt
python scripts/run_local.py
```

The script writes:

```text
data/work/sales_extracted.csv
data/work/sales_clean.csv
```

To also publish to Netezza, configure the connection and add `--load`:

```bash
export NZ_HOST=127.0.0.1
export NZ_PORT=5480
export NZ_DATABASE=JUST_DATA
export NZ_USER=admin
export NZ_PASSWORD=password
export NZ_SCHEMA=PUBLIC

python scripts/run_local.py --load
```

PowerShell:

```powershell
$env:NZ_HOST = "127.0.0.1"
$env:NZ_PORT = "5480"
$env:NZ_DATABASE = "JUST_DATA"
$env:NZ_USER = "admin"
$env:NZ_PASSWORD = "password"
$env:NZ_SCHEMA = "PUBLIC"
python scripts/run_local.py --load
```

`NZ_SCHEMA` must already exist. The example uses `PUBLIC` by default and does
not create a schema.

## Run with Airflow 3.4

Airflow 3.4 is supported on POSIX systems. On Windows, run the Airflow commands
in WSL2 (see [Windows 10/11 (WSL2)](#windows-1011-wsl2)) or a Linux container;
`airflow standalone` is not supported natively.
The PowerShell block above only sets environment variables for the local runner
and `--load`. Airflow 3.4 supports Python 3.11-3.14 (not 3.15).

### Linux/macOS

Install Airflow in a separate environment, then install the ETL dependencies:

```bash
cd examples/24_airflow_pandas_simple

python -m venv .venv-airflow
# activate it, then:
# Replace 3.12 with your Python minor version.
python -m pip install "apache-airflow==3.4.0" \
  --constraint "https://raw.githubusercontent.com/apache/airflow/constraints-3.4.0/constraints-3.12.txt"
python -m pip install -r requirements.txt

export AIRFLOW_HOME="$PWD/.airflow"
export AIRFLOW__CORE__DAGS_FOLDER="$PWD/dags"
# export NZ_* variables as shown above

airflow standalone
```

Open <http://localhost:8080>, unpause `simple_sales_etl` and trigger a run.
The DAG is paused at creation by default.

Without `NZ_*` variables the extract and transform tasks still run; only
`load_to_netezza` fails with a clear message.

### Windows 10/11 (WSL2)

Airflow is a POSIX application. The PowerShell block above is useful for the
local runner and `--load`, but do not run `airflow standalone` directly in
PowerShell.

1. Install WSL2 and Ubuntu from an elevated PowerShell:

   ```powershell
   wsl --install -d Ubuntu
   wsl --set-default-version 2
   wsl --list --verbose
   ```

   Reboot if the installer asks. Then open **Ubuntu** from the Start menu. If
   WSL reports that virtualization is unavailable, enable virtualization in the
   BIOS/UEFI or the relevant Windows optional feature.

2. Install Python and basic tools inside Ubuntu:

   ```bash
   sudo apt update
   sudo apt install -y python3 python3-venv python3-pip netcat-openbsd
   python3 --version
   ```

   Airflow 3.4 supports Python 3.11-3.14. Ubuntu 24.04 provides Python 3.12.
   On an older Ubuntu, install Python 3.12 and use `python3.12` in step 4:

   ```bash
   sudo apt install -y software-properties-common
   sudo add-apt-repository -y ppa:deadsnakes/ppa
   sudo apt update
   sudo apt install -y python3.12 python3.12-venv
   ```

3. Enter the example directory. `/mnt/d/...` works directly from WSL, but the
   Linux filesystem is faster:

   ```bash
   cd /mnt/d/<path-to-nzpy_extended>/examples/24_airflow_pandas_simple

   # Optional, faster for repeated Airflow runs:
   cp -r . ~/24_airflow_pandas_simple
   cd ~/24_airflow_pandas_simple
   ```

4. Create the environment and install Airflow:

   ```bash
   # Use python3.12 instead of python3 on an older Ubuntu:
   PYTHON=python3
   $PYTHON -m venv .venv-airflow
   source .venv-airflow/bin/activate
   python -m pip install --upgrade pip

   PYVER=$(python -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')
   python -m pip install "apache-airflow==3.4.0" \
     --constraint "https://raw.githubusercontent.com/apache/airflow/constraints-3.4.0/constraints-${PYVER}.txt"
   python -m pip install -r requirements.txt
   ```

5. Configure Airflow and Netezza. If Netezza is remote, use its hostname/IP:

   ```bash
   export AIRFLOW_HOME="$PWD/.airflow"
   export AIRFLOW__CORE__DAGS_FOLDER="$PWD/dags"

   export NZ_HOST=netezza.example.internal
   export NZ_PORT=5480
   export NZ_DATABASE=JUST_DATA
   export NZ_USER=admin
   export NZ_PASSWORD=password
   export NZ_SCHEMA=PUBLIC
   ```

   If Netezza runs on the Windows host, WSL2 cannot normally use `localhost`
   for it. The endpoint must listen on the WSL-facing host interface, not only
   on `127.0.0.1`. Use the Windows host address visible from WSL:

   ```bash
   export NZ_HOST="$(ip route show default | awk '{print $3}')"
   nc -vz "$NZ_HOST" 5480
   ```

   The Windows firewall must allow inbound TCP 5480 from the WSL network. If
   it does not, add a rule from an elevated PowerShell:

   ```powershell
   New-NetFirewallRule -DisplayName "Netezza from WSL" `
     -Direction Inbound -Protocol TCP -LocalPort 5480 -Action Allow
   ```

   Prefer a remote Netezza host. If you must expose a service on the Windows
   host, scope the firewall rule to the WSL subnet instead of allowing every
   address.

   If `host.docker.internal` resolves from your WSL distribution, it can also
   be used for a service published by Docker Desktop; otherwise the gateway IP
   above is the reliable option.

6. Start Airflow:

   ```bash
   airflow standalone
   ```

   Open <http://localhost:8080> in the Windows browser. If localhost forwarding
   does not work, run `wsl hostname -I` from PowerShell and use the first
   address: `http://<wsl-ip>:8080` (allow TCP 8080 in Windows Firewall if the
   address is blocked). The admin credentials are printed in the Airflow
   startup output.

7. Unpause `simple_sales_etl` and trigger it. Files created by the local runner
   or Airflow are inside the WSL filesystem; from Windows Explorer they are
   available under `\\wsl$\Ubuntu\home\<your-user>\...` if you copied the
   example there.

## How the load works

`load_to_netezza` calls `nzpy_extended.sync.connect()` and then:

1. `DROP TABLE <schema>.SIMPLE_SALES IF EXISTS` — a deliberate full refresh so
   rerunning the DAG does not duplicate rows;
2. `connection.load_data(...)` with explicit column types, which creates the
   table and streams all rows through Netezza's external-table protocol;
3. closes the connection and returns the row count.

This is intentionally the simplest useful load. It is not the pattern for a
large production fact table: dropping and recreating a table loses grants,
indexes and history, and a full reload is expensive. If `load_data` fails after
the `DROP`, `SIMPLE_SALES` is absent until the next successful run, so
downstream queries can fail in the meantime. For a safer design, see the
staging + transactional publish pattern in
[`examples/23_airflow_pandas_etl`](../23_airflow_pandas_etl/README.md).

## Configuration

| Variable | Required | Default | Purpose |
|---|---|---|---|
| `NZ_HOST` | for load | — | Netezza host |
| `NZ_PORT` | no | `5480` | Netezza port |
| `NZ_DATABASE` | for load | — | Database name |
| `NZ_USER` | for load | — | Database user |
| `NZ_PASSWORD` | for load | — | Database password |
| `NZ_SCHEMA` | no | `PUBLIC` | Existing target schema |
| `NZ_SSL` | no | `false` | Enable SSL |

The scripts do not load `.env` automatically; export the variables in the shell
that starts Airflow or runs the local script. In production use an Airflow
Connection or a secrets backend instead of plain environment variables.

## Tests

The tests do not need Airflow or a database:

```bash
python -m pip install -r requirements-dev.txt
python -m pytest tests -q
```

They check the sample extract, duplicate/invalid-row handling and the revenue
calculation.

## What this example leaves out

To keep the flow readable, it intentionally omits:

* XLSX input (see example 23 for `xlspy`);
* data-quality quarantine files and a rejection threshold;
* temporary staging tables and transactional publishing;
* incremental/merge loading;
* Docker Compose.

Those topics are covered by
[`examples/23_airflow_pandas_etl`](../23_airflow_pandas_etl/README.md).

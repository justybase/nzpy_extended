FROM apache/airflow:3.4.0

ARG AIRFLOW_VERSION=3.4.0

# Install the example runtime dependencies into the Airflow user's environment.
# Reinstalling the matching Airflow version lets pip keep the base image's
# dependency set consistent while resolving pandas, xlspy and nzpy-extended.
USER airflow
COPY requirements.txt /tmp/banking-etl-requirements.txt
RUN pip install --no-cache-dir \
    "apache-airflow==${AIRFLOW_VERSION}" \
    -r /tmp/banking-etl-requirements.txt

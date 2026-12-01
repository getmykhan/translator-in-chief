# Toolchain for the polyglot proof. Builds on amd64 and arm64.
#   docker build -f docker/e2e.Dockerfile -t chief-polyglot:dev .
ARG PYTHON_IMAGE=python:3.12-slim-bookworm
ARG NODE_IMAGE=node:22-bookworm-slim
ARG GO_IMAGE=golang:1.23-bookworm
ARG AIRFLOW_VERSION=2.10.5
ARG PYSPARK_SPEC=pyspark==3.5.*
ARG TORCH_INDEX=https://download.pytorch.org/whl/cpu
ARG RUST_TOOLCHAIN=1.100.1

FROM ${NODE_IMAGE} AS node
FROM ${GO_IMAGE} AS go

FROM ${PYTHON_IMAGE}
ARG AIRFLOW_VERSION
ARG PYSPARK_SPEC
ARG TORCH_INDEX
ARG RUST_TOOLCHAIN

RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      build-essential pkg-config git sqlite3 postgresql-client faketime \
      default-jre-headless curl ca-certificates \
 && ln -s "$(dirname "$(dirname "$(readlink -f /usr/bin/java)")")" /usr/lib/jvm/chief-java \
 && ln -s "$(find /usr/lib -name libfaketime.so.1 -path '*faketime*' | head -n1)" /usr/local/lib/libfaketime.so.1 \
 && rm -rf /var/lib/apt/lists/*
ENV JAVA_HOME=/usr/lib/jvm/chief-java \
    CHIEF_LIBFAKETIME=/usr/local/lib/libfaketime.so.1

COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
 && ln -s ../lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx
COPY --from=go /usr/local/go /usr/local/go
ENV PATH=/usr/local/go/bin:/usr/local/cargo/bin:$PATH \
    RUSTUP_HOME=/usr/local/rustup CARGO_HOME=/usr/local/cargo

RUN curl -fsSL https://sh.rustup.rs | sh -s -- -y --profile minimal --default-toolchain "${RUST_TOOLCHAIN}" \
 && chmod -R a+rX /usr/local/rustup /usr/local/cargo

# Every pip layer passes the Airflow constraints, so a later layer cannot move Airflow's pinned dependencies.
ARG AIRFLOW_CONSTRAINTS=https://raw.githubusercontent.com/apache/airflow/constraints-${AIRFLOW_VERSION}/constraints-3.12.txt
RUN pip install --no-cache-dir "apache-airflow==${AIRFLOW_VERSION}" --constraint "${AIRFLOW_CONSTRAINTS}"
RUN pip install --no-cache-dir "${PYSPARK_SPEC}" --constraint "${AIRFLOW_CONSTRAINTS}"
RUN pip install --no-cache-dir torch --index-url "${TORCH_INDEX}" --constraint "${AIRFLOW_CONSTRAINTS}"
RUN pip install --no-cache-dir fastapi uvicorn requests pytest --constraint "${AIRFLOW_CONSTRAINTS}"

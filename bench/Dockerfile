# Toolchain for the Translator in Chief benchmark: Python, Node (TypeScript via type stripping), Rust.
# Agents run on the host; every python3/node/cargo/chief call they make is routed into this image.
FROM node:24-trixie-slim AS node

FROM rust:1-slim-trixie
COPY --from=node /usr/local/bin/node /usr/local/bin/node
RUN apt-get update \
 && apt-get install -y --no-install-recommends python3 ca-certificates git \
 && rm -rf /var/lib/apt/lists/*
# Warm the registry with crates translations commonly reach for, so runs do not stall on downloads.
RUN cargo new --lib /tmp/warm && cd /tmp/warm \
 && cargo add serde --features derive \
 && cargo add serde_json regex num-bigint num-traits num-integer rust_decimal chrono \
      unicode-segmentation unicode-normalization once_cell \
 && cargo fetch && rm -rf /tmp/warm
ENV CARGO_TARGET_DIR=/target
WORKDIR /work

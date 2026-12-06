# syntax=docker/dockerfile:1
#
# dftps-signer: the only holder of DFTPS's Binance key (README.md at the repository
# root: "The Binance key: dftps-signer").
#
# Build (from this directory; Compose does this for `make up`):
#   docker build -t dfps/signer .
#
# Behind a TLS-intercepting corporate proxy, pass its CA bundle as a BuildKit
# secret (it is never written into an image layer):
#   docker build --secret id=extra_ca,src=/path/to/ca-bundle.pem ...

FROM rust:1-slim-trixie AS build
WORKDIR /src
COPY Cargo.toml Cargo.lock ./
COPY src ./src
# --locked: exactly the dependency versions in Cargo.lock, checksums verified.
RUN --mount=type=secret,id=extra_ca \
    --mount=type=cache,target=/usr/local/cargo/registry \
    --mount=type=cache,target=/src/target \
    if [ -s /run/secrets/extra_ca ]; then export CARGO_HTTP_CAINFO=/run/secrets/extra_ca; fi; \
    cargo build --release --locked \
    && install -m 0755 target/release/dftps-signer /usr/local/bin/dftps-signer

FROM debian:trixie-slim

# The signer runs as its own user (10002), in a group (10100) whose members may
# open its socket: Compose gives the exchange-service that group, and nothing
# else. The key file and the key-use log are the signer user's alone (0600).
RUN groupadd --system --gid 10100 dftps-signer-clients \
    && useradd --system --uid 10002 --gid 10100 --no-create-home \
       --home-dir /var/lib/dftps-signer --shell /usr/sbin/nologin dftps-signer \
    && install -d -o 10002 -g 10100 -m 0700 /var/lib/dftps-signer \
    && install -d -o 10002 -g 10100 -m 0750 /run/dftps-signer

COPY --from=build /usr/local/bin/dftps-signer /usr/local/bin/dftps-signer

USER 10002:10100
VOLUME ["/var/lib/dftps-signer", "/run/dftps-signer"]
ENTRYPOINT ["dftps-signer"]
CMD ["serve"]

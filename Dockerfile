# ==========================================
# Stage 1: Build TypeScript Frontend Bundle
# ==========================================
FROM node:24-alpine AS frontend-builder
WORKDIR /app/frontend

COPY frontend/package.json ./
RUN npm install --legacy-peer-deps

COPY frontend/ .env ./
RUN npm run build

# ==========================================
# Stage 2: Build Rust Backend & Bot Binaries
# ==========================================
FROM rust:1.89-slim-bookworm AS rust-builder
WORKDIR /app

RUN apt-get update && apt-get install -y pkg-config libssl-dev curl && rm -rf /var/lib/apt/lists/*

COPY Cargo.toml ./
COPY backend/Cargo.toml backend/Cargo.lock ./backend/
COPY backend/src/ ./backend/src

RUN cargo build --release --manifest-path backend/Cargo.toml --bin market --bin market_maker

# ==========================================
# Stage 3: Minimal Runtime Image
# ==========================================
FROM debian:bookworm-slim AS runtime
WORKDIR /app

RUN apt-get update && apt-get install -y ca-certificates curl && rm -rf /var/lib/apt/lists/*

# Copy compiled binaries
COPY --from=rust-builder /app/target/release/market /usr/local/bin/market
COPY --from=rust-builder /app/target/release/market_maker /usr/local/bin/market_maker

# Copy static frontend assets
COPY --from=frontend-builder /app/frontend/dist /app/frontend/dist

# Default environment configuration
ENV PORT=8080
ENV HOST=0.0.0.0
ENV DATABASE_URL=sqlite:///data/market.db
ENV RUST_LOG=info

# Expose web server port
EXPOSE 8080

CMD ["/usr/local/bin/market"]

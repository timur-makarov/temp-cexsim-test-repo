# Architecture

A simulated exchange. Users trade spot-style symbols (BTC-USD and the like) on a central limit order book run
by the Rust backend, and trade prediction markets whose orders are signed with EIP-712 and settled on an EVM
chain (a local `anvil` in development and in the tests). A TypeScript single-page app is the user interface,
served by the backend from `frontend/dist`. Market-maker bots trade through the same HTTP API.

## Areas

| Area | Paths | Holds |
|---|---|---|
| Backend entry and wiring | backend/src/main.rs, backend/src/lib.rs, backend/src/config.rs, backend/src/error.rs, backend/src/openapi.rs, backend/Cargo.toml | The server start, the routes, settings read from the environment, error answers, the Swagger page |
| Database | backend/src/platform/** | Opening the SQLite database and the tables of users, orders, trades, positions and candles |
| Spot orders | backend/src/domains/order/** | Placing, matching, cancelling and listing orders; fills, positions, closing a position; a user's live order stream |
| Market data | backend/src/domains/market/** | Order book depth, recent trades, price chart candles, the health answer, the live market stream |
| Users and sign-in | backend/src/domains/user/** | Creating users and who a request is: a bearer token, an address or a bot id |
| Prediction markets | backend/src/domains/prediction_market/** | Prediction markets and groups, their signed orders and order book, the faucet, resolving and redeeming, settlement on the chain, the operator's signing key |
| Market-maker bots | backend/src/bin/** | The `market_maker` program that places random orders through the API |
| Backend tests | backend/tests/** | End-to-end tests over HTTP and websockets; the prediction market ones start `anvil` and deploy the contracts |
| Contracts | contracts/** | The Solidity contracts: the MakarCoin token, conditional tokens, the exchange, the test oracle, account abstraction (smart accounts, paymaster); their tests and deploy scripts |
| Deploy script | scripts/** | The shell script that waits for the chain, deploys the contracts and copies their addresses |
| Frontend screens | frontend/src/components/**, frontend/src/main.ts, frontend/src/styles/**, frontend/index.html | The trading screen: order form, order book, trades, chart, positions, prediction markets, header |
| Frontend services | frontend/src/services/** | Calls to the backend API and websockets, wallet sign-in (Web3Auth), smart accounts, contract calls, profit and loss |
| Frontend build | frontend/package.json, frontend/package-lock.json, frontend/tsconfig.json, frontend/vite.config.ts, frontend/src/contracts/** | The frontend's dependencies, build settings and the deployed contract addresses it reads |

## How a request flows

- Each backend domain has the same layers: `handler.rs` (HTTP routes, request and answer types from `dto.rs`)
  calls `service.rs` (the rules), which calls `repo.rs` (SQL). A handler never reaches a repository. Only
  `platform/` opens the database; a repository gets the pool it opened.
- A domain may use another domain's service or types (orders read the user service to know who is signed in;
  market data reads order types), never another domain's repository.
- Spot matching runs inside one SQLite `BEGIN IMMEDIATE` transaction per order, price-time priority with
  partial fills, in `order/service.rs` and `order/repo.rs`.
- Prediction market orders are matched in memory (`orderbook.rs`); matches go through a queue to
  `settlement.rs`, which sends them to the `CTFExchange` contract with the operator key (`blockchain.rs`).
- The frontend reaches the backend only through `frontend/src/services/api.ts` (HTTP) and
  `frontend/src/services/websocket.ts`; components never call `fetch` themselves.

## Running it

- `make dev` runs the backend on port 8080 with `market.db` in the current folder; `make test` runs the Rust
  tests, which need `anvil` and `forge` on `PATH`; `make test-contracts` runs the Foundry tests.
- `docker compose up` runs a local chain, deploys the contracts, the web server and three market-maker bots.
- Rail's driving checks are in `.rail/checks/`: they start the backend on a free port with its own database.

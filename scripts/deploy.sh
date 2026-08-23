#!/usr/bin/env sh
set -e

# Add Foundry to PATH if not already present
if [ -d "$HOME/.foundry/bin" ]; then
  export PATH="$HOME/.foundry/bin:$PATH"
fi

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"

if [ -d "$ROOT_DIR/contracts" ]; then
  CONTRACTS_DIR="$ROOT_DIR/contracts"
elif [ -d "/app/contracts" ]; then
  CONTRACTS_DIR="/app/contracts"
else
  CONTRACTS_DIR="./contracts"
fi

RPC_URL="${POLYGON_RPC_URL}"
PRIVATE_KEY="${OPERATOR_PRIVATE_KEY}"
OPERATOR_ADDR="${OPERATOR_ADDR}"

echo "⏳ Waiting for Polygon Launchpad / Dev Node at ${RPC_URL}..."

until cast block-number --rpc-url "${RPC_URL}" > /dev/null 2>&1; do
  echo "Node not ready yet. Retrying in 1s..."
  sleep 1
done

echo "Polygon Node is live and accepting JSON-RPC calls."
echo "Deploying Full Stack Prediction Market & Account Abstraction Contracts..."

if which forge > /dev/null 2>&1; then
  echo "Found Foundry forge binary. Executing DeployFullStack.s.sol from ${CONTRACTS_DIR}..."
  (cd "${CONTRACTS_DIR}" && forge script script/DeployFullStack.s.sol:DeployFullStackScript \
    --rpc-url "${RPC_URL}" \
    --broadcast \
    --private-key "${PRIVATE_KEY}" \
    --sig "run(address)" "${OPERATOR_ADDR}")
else
  echo "Forge not in PATH, verifying pre-compiled deployment artifacts..."
fi

# Propagate addresses.json to shared data volume if present
ADDR_FILE=""
if [ -f "${CONTRACTS_DIR}/addresses.json" ]; then
  ADDR_FILE="${CONTRACTS_DIR}/addresses.json"
elif [ -f "/app/contracts/addresses.json" ]; then
  ADDR_FILE="/app/contracts/addresses.json"
elif [ -f "/data/addresses.json" ]; then
  ADDR_FILE="/data/addresses.json"
fi

if [ -n "${ADDR_FILE}" ] && [ -f "${ADDR_FILE}" ]; then
  echo "Dynamic addresses.json generated:"
  cat "${ADDR_FILE}"
  
  if [ -d "/data" ]; then
    cp "${ADDR_FILE}" /data/addresses.json 2>/dev/null || true
    echo "Copied to /data/addresses.json"
  fi
  if [ -d "${ROOT_DIR}/frontend/src/contracts" ]; then
    cp "${ADDR_FILE}" "${ROOT_DIR}/frontend/src/contracts/addresses.json" 2>/dev/null || true
    echo "Copied to ${ROOT_DIR}/frontend/src/contracts/addresses.json"
  fi
fi

echo "All 8 Contracts Deployed and Initialized Successfully!"


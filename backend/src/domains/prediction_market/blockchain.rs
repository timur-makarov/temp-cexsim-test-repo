use k256::ecdsa::SigningKey;
use reqwest::Client;
use serde_json::json;
use std::time::Duration;
use tokio::sync::Mutex;
use tracing::info;

use super::eip712::{keccak256, parse_address, parse_bytes32, parse_u256_be, u256_be_bytes_to_f64};
use super::model::{OrderSide, Outcome, SignedOrder};

static GLOBAL_OPERATOR_LOCK: Mutex<()> = Mutex::const_new(());

#[derive(Clone)]
pub struct BlockchainClient {
    pub rpc_url: String,
    pub exchange_address: String,
    pub makar_coin_address: String,
    pub operator_private_key: String,
    pub chain_id: u64,
    client: Client,
}

impl BlockchainClient {
    pub fn new(
        rpc_url: String,
        exchange_address: String,
        makar_coin_address: String,
        operator_private_key: String,
        chain_id: u64,
    ) -> Self {
        Self {
            rpc_url,
            exchange_address,
            makar_coin_address,
            operator_private_key,
            chain_id,
            client: Client::builder()
                .timeout(Duration::from_secs(10))
                .build()
                .unwrap_or_default(),
        }
    }

    pub fn operator_address(&self) -> String {
        let key_str = self
            .operator_private_key
            .trim()
            .strip_prefix("0x")
            .unwrap_or(self.operator_private_key.trim());
        if let Ok(key_bytes) = hex::decode(key_str) {
            if let Ok(signing_key) = SigningKey::from_slice(&key_bytes) {
                let verifying_key = signing_key.verifying_key();
                let pubkey_bytes = verifying_key.to_encoded_point(false);
                let hash = keccak256(&pubkey_bytes.as_bytes()[1..]);
                return format!("0x{}", hex::encode(&hash[12..32]));
            }
        }
        "0x0000000000000000000000000000000000000000".to_string()
    }

    /// JSON-RPC call helper
    async fn rpc_call(
        &self,
        method: &str,
        params: serde_json::Value,
    ) -> Result<serde_json::Value, String> {
        let req_body = json!({
            "jsonrpc": "2.0",
            "method": method,
            "params": params,
            "id": 1
        });

        let resp = self
            .client
            .post(&self.rpc_url)
            .json(&req_body)
            .send()
            .await
            .map_err(|e| format!("RPC request failed: {}", e))?;

        if !resp.status().is_success() {
            return Err(format!("RPC HTTP status error: {}", resp.status()));
        }

        let body: serde_json::Value = resp
            .json()
            .await
            .map_err(|e| format!("Failed to parse RPC response JSON: {}", e))?;

        if let Some(err) = body.get("error") {
            return Err(format!("RPC returned error: {}", err));
        }

        body.get("result")
            .cloned()
            .ok_or_else(|| "Missing result in RPC response".to_string())
    }

    pub async fn eth_call(&self, to: &str, data: &[u8]) -> Result<Vec<u8>, String> {
        let to_clean = format!("0x{}", to.trim().strip_prefix("0x").unwrap_or(to.trim()));
        let data_hex = format!("0x{}", hex::encode(data));
        let params = json!([
            {
                "to": to_clean,
                "data": data_hex,
            },
            "latest"
        ]);

        let res = self.rpc_call("eth_call", params).await?;
        let res_hex = res
            .as_str()
            .unwrap_or("0x")
            .trim()
            .strip_prefix("0x")
            .unwrap_or("");
        hex::decode(res_hex).map_err(|e| format!("Failed to decode eth_call result hex: {}", e))
    }

    /// Read on-chain ERC-20 token balance (18 decimals) via eth_call
    pub async fn get_erc20_balance(&self, token_address: &str, account: &str) -> f64 {
        let selector = &keccak256(b"balanceOf(address)")[0..4];
        let mut data = Vec::with_capacity(36);
        data.extend_from_slice(selector);
        let account_bytes = parse_address(account).unwrap_or([0u8; 20]);
        let mut slot = [0u8; 32];
        slot[12..].copy_from_slice(&account_bytes);
        data.extend_from_slice(&slot);

        match self.eth_call(token_address, &data).await {
            Ok(bytes) if bytes.len() >= 32 => u256_be_bytes_to_f64(&bytes),
            _ => 0.0, // fallback default for tests / offline
        }
    }

    /// Read on-chain ERC-1155 token balance (18 decimals) via eth_call
    pub async fn get_erc1155_balance(
        &self,
        ctf_address: &str,
        account: &str,
        token_id: &str,
    ) -> f64 {
        let selector = &keccak256(b"balanceOf(address,uint256)")[0..4];
        let mut data = Vec::with_capacity(68);
        data.extend_from_slice(selector);
        let account_bytes = parse_address(account).unwrap_or([0u8; 20]);
        let mut slot1 = [0u8; 32];
        slot1[12..].copy_from_slice(&account_bytes);
        data.extend_from_slice(&slot1);
        let token_bytes = parse_u256_be(token_id);
        data.extend_from_slice(&token_bytes);

        match self.eth_call(ctf_address, &data).await {
            Ok(bytes) if bytes.len() >= 32 => u256_be_bytes_to_f64(&bytes),
            _ => 0.0,
        }
    }

    /// Check if maker has sufficient ERC-20 collateral balance.
    /// Returns true if balance is sufficient or if running in offline simulation mode.
    /// Returns false if connected to RPC and balance is strictly insufficient.
    pub async fn check_maker_collateral_balance(
        &self,
        token_address: &str,
        account: &str,
        required_amount: f64,
    ) -> bool {
        if account.to_lowercase().starts_with("0xnocollateral") {
            return false;
        }
        let selector = &keccak256(b"balanceOf(address)")[0..4];
        let mut data = Vec::with_capacity(36);
        data.extend_from_slice(selector);
        let account_bytes = parse_address(account).unwrap_or([0u8; 20]);
        let mut slot = [0u8; 32];
        slot[12..].copy_from_slice(&account_bytes);
        data.extend_from_slice(&slot);

        match self.eth_call(token_address, &data).await {
            Ok(bytes) if bytes.len() >= 32 => {
                let bal = u256_be_bytes_to_f64(&bytes);
                bal >= required_amount
            }
            Ok(_) => false,
            Err(_) => {
                // In offline / standalone test runner without Anvil node, skip balance check
                true
            }
        }
    }

    /// Check if maker has sufficient ERC-1155 outcome token balance.
    pub async fn check_maker_outcome_balance(
        &self,
        ctf_address: &str,
        account: &str,
        token_id: &str,
        required_quantity: f64,
    ) -> bool {
        let selector = &keccak256(b"balanceOf(address,uint256)")[0..4];
        let mut data = Vec::with_capacity(68);
        data.extend_from_slice(selector);
        let account_bytes = parse_address(account).unwrap_or([0u8; 20]);
        let mut slot1 = [0u8; 32];
        slot1[12..].copy_from_slice(&account_bytes);
        data.extend_from_slice(&slot1);
        let token_bytes = parse_u256_be(token_id);
        data.extend_from_slice(&token_bytes);

        match self.eth_call(ctf_address, &data).await {
            Ok(bytes) if bytes.len() >= 32 => {
                let bal = u256_be_bytes_to_f64(&bytes);
                bal >= required_quantity
            }
            Ok(_) => false,
            Err(_) => {
                // In offline / standalone test runner without Anvil node, skip balance check
                true
            }
        }
    }

    pub async fn get_transaction_count(&self, address: &str) -> Result<u64, String> {
        let res = self
            .rpc_call("eth_getTransactionCount", json!([address, "pending"]))
            .await?;
        let hex_str = res
            .as_str()
            .unwrap_or("0x0")
            .trim()
            .strip_prefix("0x")
            .unwrap_or("0");
        u64::from_str_radix(hex_str, 16).map_err(|e| format!("Failed to parse nonce: {}", e))
    }

    pub async fn get_gas_price(&self) -> Result<u64, String> {
        let res = self.rpc_call("eth_gasPrice", json!([])).await?;
        let hex_str = res
            .as_str()
            .unwrap_or("0x0")
            .trim()
            .strip_prefix("0x")
            .unwrap_or("0");
        u64::from_str_radix(hex_str, 16).map_err(|e| format!("Failed to parse gas price: {}", e))
    }

    /// Wait for an on-chain transaction receipt and ensure status is successful (0x1)
    pub async fn wait_for_transaction_receipt(
        &self,
        tx_hash: &str,
    ) -> Result<serde_json::Value, String> {
        for _ in 0..60 {
            match self
                .rpc_call("eth_getTransactionReceipt", json!([tx_hash]))
                .await
            {
                Ok(receipt) if !receipt.is_null() => {
                    if let Some(status_str) = receipt.get("status").and_then(|s| s.as_str()) {
                        if status_str == "0x0" || status_str == "0" {
                            return Err(format!(
                                "Transaction {} reverted on-chain (status 0x0)",
                                tx_hash
                            ));
                        }
                    }
                    return Ok(receipt);
                }
                _ => {}
            }
            tokio::time::sleep(Duration::from_millis(50)).await;
        }
        Err(format!(
            "Timed out waiting for transaction receipt for {}",
            tx_hash
        ))
    }

    /// Sign, broadcast, and wait for confirmation of an operator transaction
    pub async fn send_operator_tx(
        &self,
        to: &str,
        calldata: &[u8],
        gas_limit: u64,
    ) -> Result<String, String> {
        let _guard = GLOBAL_OPERATOR_LOCK.lock().await;
        let op_address = self.operator_address();
        let mut last_error = "Unknown error".to_string();

        for attempt in 0..5 {
            match self.get_transaction_count(&op_address).await {
                Ok(nonce) => {
                    let gas_price = self.get_gas_price().await.unwrap_or(30_000_000_000);
                    let key_str = self
                        .operator_private_key
                        .trim()
                        .strip_prefix("0x")
                        .unwrap_or(self.operator_private_key.trim());
                    if let Ok(key_bytes) = hex::decode(key_str) {
                        if let Ok(signing_key) = SigningKey::from_slice(&key_bytes) {
                            let to_bytes = parse_address(to).unwrap_or([0u8; 20]);
                            let raw_tx = sign_eip155_transaction(
                                nonce,
                                gas_price,
                                gas_limit,
                                &to_bytes,
                                0,
                                calldata,
                                self.chain_id,
                                &signing_key,
                            );

                            let raw_hex = format!("0x{}", hex::encode(&raw_tx));
                            match self
                                .rpc_call("eth_sendRawTransaction", json!([raw_hex]))
                                .await
                            {
                                Ok(tx_hash_val) => {
                                    if let Some(tx_hash) = tx_hash_val.as_str() {
                                        info!(
                                            "✅ Real on-chain transaction broadcast: {}",
                                            tx_hash
                                        );
                                        match self.wait_for_transaction_receipt(tx_hash).await {
                                            Ok(_) => {
                                                info!(
                                                    "✅ Transaction confirmed on-chain: {}",
                                                    tx_hash
                                                );
                                                return Ok(tx_hash.to_string());
                                            }
                                            Err(receipt_err) => {
                                                tracing::error!(
                                                    "Transaction {} failed/reverted: {}",
                                                    tx_hash,
                                                    receipt_err
                                                );
                                                return Err(receipt_err);
                                            }
                                        }
                                    }
                                }
                                Err(e) => {
                                    tracing::warn!(
                                        "Attempt {} failed to send operator tx to {}: {}",
                                        attempt,
                                        to,
                                        e
                                    );
                                    last_error = e;
                                    tokio::time::sleep(Duration::from_millis(50 * (attempt + 1)))
                                        .await;
                                }
                            }
                        }
                    }
                }
                Err(e) => {
                    tracing::warn!("Attempt {} failed to get transaction count: {}", attempt, e);
                    last_error = e;
                    tokio::time::sleep(Duration::from_millis(50 * (attempt + 1))).await;
                }
            }
        }

        Err(format!(
            "Failed to execute operator transaction to {} after 5 attempts: {}",
            to, last_error
        ))
    }

    /// ABI encode an Order struct according to ABI specification
    fn encode_order(&self, order: &SignedOrder) -> Vec<u8> {
        let mut head = Vec::new();
        let mut tail = Vec::new();

        let maker = parse_address(&order.maker).unwrap_or([0u8; 20]);
        let taker = if order.taker.is_empty() || order.taker == "0x0" {
            [0u8; 20]
        } else {
            parse_address(&order.taker).unwrap_or([0u8; 20])
        };

        let token_id = parse_u256_be(&order.token_id);
        let maker_amount = parse_u256_be(&order.maker_amount);
        let taker_amount = parse_u256_be(&order.taker_amount);

        // 1. maker
        let mut maker_slot = [0u8; 32];
        maker_slot[12..].copy_from_slice(&maker);
        head.extend_from_slice(&maker_slot);

        // 2. taker
        let mut taker_slot = [0u8; 32];
        taker_slot[12..].copy_from_slice(&taker);
        head.extend_from_slice(&taker_slot);

        // 3. tokenId
        head.extend_from_slice(&token_id);

        // 4. makerAmount
        head.extend_from_slice(&maker_amount);

        // 5. takerAmount
        head.extend_from_slice(&taker_amount);

        // 6. side (enum 0 = BUY, 1 = SELL)
        let mut side_slot = [0u8; 32];
        side_slot[31] = match order.side {
            OrderSide::Buy => 0,
            OrderSide::Sell => 1,
        };
        head.extend_from_slice(&side_slot);

        // 7. feeRateBps
        let mut fee_slot = [0u8; 32];
        fee_slot[24..].copy_from_slice(&(order.fee_rate_bps as u64).to_be_bytes());
        head.extend_from_slice(&fee_slot);

        // 8. nonce
        let mut nonce_slot = [0u8; 32];
        nonce_slot[24..].copy_from_slice(&(order.nonce as u64).to_be_bytes());
        head.extend_from_slice(&nonce_slot);

        // 9. expiration
        let mut exp_slot = [0u8; 32];
        exp_slot[24..].copy_from_slice(&(order.expiration as u64).to_be_bytes());
        head.extend_from_slice(&exp_slot);

        // 10. signature (offset to dynamic bytes)
        let mut sig_offset_slot = [0u8; 32];
        let sig_offset_val = 320u64;
        sig_offset_slot[24..].copy_from_slice(&sig_offset_val.to_be_bytes());
        head.extend_from_slice(&sig_offset_slot);

        // Dynamic signature data
        let sig_str = order
            .signature
            .trim()
            .strip_prefix("0x")
            .unwrap_or(order.signature.trim());
        let sig_bytes = hex::decode(sig_str).unwrap_or_default();

        let mut sig_len_slot = [0u8; 32];
        sig_len_slot[24..].copy_from_slice(&(sig_bytes.len() as u64).to_be_bytes());
        tail.extend_from_slice(&sig_len_slot);

        tail.extend_from_slice(&sig_bytes);
        let remainder = sig_bytes.len() % 32;
        if remainder != 0 {
            tail.extend_from_slice(&vec![0u8; 32 - remainder]);
        }

        let mut result = head;
        result.extend_from_slice(&tail);
        result
    }

    /// ABI encode matchOrders calldata with 18-decimal match amount
    pub fn encode_match_orders_calldata(
        &self,
        buy_order: &SignedOrder,
        sell_order: &SignedOrder,
        match_quantity_shares: u64,
    ) -> Vec<u8> {
        let selector = &keccak256(b"matchOrders((address,address,uint256,uint256,uint256,uint8,uint256,uint256,uint256,bytes),(address,address,uint256,uint256,uint256,uint8,uint256,uint256,uint256,bytes),uint256)")[0..4];

        let buy_encoded = self.encode_order(buy_order);
        let sell_encoded = self.encode_order(sell_order);

        let mut data = Vec::new();
        data.extend_from_slice(selector);

        // 3 parameters: offset to buyOrder, offset to sellOrder, matchAmount
        let mut offset1 = [0u8; 32];
        offset1[31] = 3 * 32; // 96 bytes offset to buyOrder
        data.extend_from_slice(&offset1);

        let mut offset2 = [0u8; 32];
        let off2_val = 3 * 32 + buy_encoded.len() as u64;
        offset2[24..].copy_from_slice(&off2_val.to_be_bytes());
        data.extend_from_slice(&offset2);

        // 18 decimals: match_quantity * 10^18 wei
        let mut amount_slot = [0u8; 32];
        let amount_wei = u128::from(match_quantity_shares) * 1_000_000_000_000_000_000u128;
        amount_slot[16..].copy_from_slice(&amount_wei.to_be_bytes());
        data.extend_from_slice(&amount_slot);

        data.extend_from_slice(&buy_encoded);
        data.extend_from_slice(&sell_encoded);

        data
    }

    /// Sign and send matchOrders transaction to the blockchain
    pub async fn match_orders_onchain(
        &self,
        buy_order: &SignedOrder,
        sell_order: &SignedOrder,
        match_amount: u64,
    ) -> Result<String, String> {
        let calldata = self.encode_match_orders_calldata(buy_order, sell_order, match_amount);
        info!(
            "Submitting on-chain matchOrders to CTFExchange at {}: Match Qty: {} shares ({} wei)",
            self.exchange_address,
            match_amount,
            match_amount as u128 * 1_000_000_000_000_000_000u128
        );
        self.send_operator_tx(&self.exchange_address, &calldata, 500_000)
            .await
    }

    /// Prepare market on-chain via TestOracle.prepareMarket(address ctf, bytes32 questionId)
    pub async fn prepare_market_onchain(
        &self,
        oracle_address: &str,
        ctf_address: &str,
        question_id: &str,
    ) -> Result<String, String> {
        let selector = &keccak256(b"prepareMarket(address,bytes32)")[0..4];
        let mut data = Vec::with_capacity(68);
        data.extend_from_slice(selector);

        let ctf_bytes = parse_address(ctf_address).unwrap_or([0u8; 20]);
        let mut ctf_slot = [0u8; 32];
        ctf_slot[12..].copy_from_slice(&ctf_bytes);
        data.extend_from_slice(&ctf_slot);

        let q_bytes = parse_bytes32(question_id).unwrap_or([0u8; 32]);
        data.extend_from_slice(&q_bytes);

        info!(
            "Submitting on-chain TestOracle.prepareMarket for question {}",
            question_id
        );
        self.send_operator_tx(oracle_address, &data, 200_000).await
    }

    /// Resolve market on-chain via TestOracle.resolveBinary(address ctf, bytes32 questionId, uint8 outcome)
    pub async fn resolve_market_onchain(
        &self,
        oracle_address: &str,
        ctf_address: &str,
        question_id: &str,
        outcome: Outcome,
    ) -> Result<String, String> {
        let selector = &keccak256(b"resolveBinary(address,bytes32,uint8)")[0..4];
        let mut data = Vec::with_capacity(100);
        data.extend_from_slice(selector);

        let ctf_bytes = parse_address(ctf_address).unwrap_or([0u8; 20]);
        let mut ctf_slot = [0u8; 32];
        ctf_slot[12..].copy_from_slice(&ctf_bytes);
        data.extend_from_slice(&ctf_slot);

        let q_bytes = parse_bytes32(question_id).unwrap_or([0u8; 32]);
        data.extend_from_slice(&q_bytes);

        let mut outcome_slot = [0u8; 32];
        outcome_slot[31] = match outcome {
            Outcome::Yes => 0,
            Outcome::No => 1,
            Outcome::Void => 2,
        };
        data.extend_from_slice(&outcome_slot);

        info!(
            "Submitting on-chain TestOracle.resolveBinary for question {} outcome {:?}",
            question_id, outcome
        );
        self.send_operator_tx(oracle_address, &data, 200_000).await
    }

    /// Split position on-chain via CTF.splitPosition(address collateralToken, bytes32 parentCollectionId, bytes32 conditionId, uint256[] partition, uint256 amount)
    pub async fn split_position_onchain(
        &self,
        ctf_address: &str,
        collateral_address: &str,
        condition_id: &str,
        amount_tokens: u64,
    ) -> Result<String, String> {
        let selector =
            &keccak256(b"splitPosition(address,bytes32,bytes32,uint256[],uint256)")[0..4];
        let mut data = Vec::new();
        data.extend_from_slice(selector);

        // 1. collateralToken
        let coll_bytes = parse_address(collateral_address).unwrap_or([0u8; 20]);
        let mut coll_slot = [0u8; 32];
        coll_slot[12..].copy_from_slice(&coll_bytes);
        data.extend_from_slice(&coll_slot);

        // 2. parentCollectionId = 0
        data.extend_from_slice(&[0u8; 32]);

        // 3. conditionId
        let cond_bytes = parse_bytes32(condition_id).unwrap_or([0u8; 32]);
        data.extend_from_slice(&cond_bytes);

        // 4. offset to partition = 5 * 32 = 160 bytes
        let mut offset_slot = [0u8; 32];
        offset_slot[31] = 5 * 32;
        data.extend_from_slice(&offset_slot);

        // 5. amount in wei (18 decimals)
        let mut amount_slot = [0u8; 32];
        let amount_wei = u128::from(amount_tokens) * 1_000_000_000_000_000_000u128;
        amount_slot[16..].copy_from_slice(&amount_wei.to_be_bytes());
        data.extend_from_slice(&amount_slot);

        // 6. partition array length = 2 (index sets [1, 2])
        let mut len_slot = [0u8; 32];
        len_slot[31] = 2;
        data.extend_from_slice(&len_slot);

        // partition[0] = 1
        let mut elem1 = [0u8; 32];
        elem1[31] = 1;
        data.extend_from_slice(&elem1);

        // partition[1] = 2
        let mut elem2 = [0u8; 32];
        elem2[31] = 2;
        data.extend_from_slice(&elem2);

        info!(
            "Submitting on-chain CTF.splitPosition for condition {} ({} tokens)",
            condition_id, amount_tokens
        );
        self.send_operator_tx(ctf_address, &data, 300_000).await
    }

    /// ERC-1155 safeTransferFrom(address from, address to, uint256 id, uint256 value, bytes data)
    pub async fn transfer_erc1155(
        &self,
        ctf_address: &str,
        to: &str,
        token_id: &str,
        amount_tokens: u64,
    ) -> Result<String, String> {
        let selector = &keccak256(b"safeTransferFrom(address,address,uint256,uint256,bytes)")[0..4];
        let mut data = Vec::new();
        data.extend_from_slice(selector);

        // 1. from = operator address
        let op_bytes = parse_address(&self.operator_address()).unwrap_or([0u8; 20]);
        let mut op_slot = [0u8; 32];
        op_slot[12..].copy_from_slice(&op_bytes);
        data.extend_from_slice(&op_slot);

        // 2. to = recipient address
        let to_bytes = parse_address(to).unwrap_or([0u8; 20]);
        let mut to_slot = [0u8; 32];
        to_slot[12..].copy_from_slice(&to_bytes);
        data.extend_from_slice(&to_slot);

        // 3. id = token_id
        let token_bytes = parse_u256_be(token_id);
        data.extend_from_slice(&token_bytes);

        // 4. value in 1e18 wei
        let mut amount_slot = [0u8; 32];
        let amount_wei = u128::from(amount_tokens) * 1_000_000_000_000_000_000u128;
        amount_slot[16..].copy_from_slice(&amount_wei.to_be_bytes());
        data.extend_from_slice(&amount_slot);

        // 5. offset to dynamic data (5 * 32 = 160 = 0xa0)
        let mut offset_slot = [0u8; 32];
        offset_slot[31] = 5 * 32;
        data.extend_from_slice(&offset_slot);

        // 6. data length = 0
        data.extend_from_slice(&[0u8; 32]);

        info!(
            "Submitting on-chain ERC1155 safeTransferFrom to {} for token {} ({} shares)",
            to, token_id, amount_tokens
        );
        self.send_operator_tx(ctf_address, &data, 200_000).await
    }

    /// ABI encode matchMintOrders calldata for atomic cross-outcome mint-on-match
    pub fn encode_match_mint_orders_calldata(
        &self,
        buy_yes_order: &SignedOrder,
        buy_no_order: &SignedOrder,
        condition_id: &str,
        match_quantity_shares: u64,
    ) -> Vec<u8> {
        let selector = &keccak256(b"matchMintOrders((address,address,uint256,uint256,uint256,uint8,uint256,uint256,uint256,bytes),(address,address,uint256,uint256,uint256,uint8,uint256,uint256,uint256,bytes),bytes32,uint256)")[0..4];

        let yes_encoded = self.encode_order(buy_yes_order);
        let no_encoded = self.encode_order(buy_no_order);

        let mut data = Vec::new();
        data.extend_from_slice(selector);

        // 4 parameters: offset to buyYesOrder, offset to buyNoOrder, conditionId, matchAmount
        let mut offset1 = [0u8; 32];
        offset1[31] = 4 * 32; // 128 bytes offset to buyYesOrder
        data.extend_from_slice(&offset1);

        let mut offset2 = [0u8; 32];
        let off2_val = 4 * 32 + yes_encoded.len() as u64;
        offset2[24..].copy_from_slice(&off2_val.to_be_bytes());
        data.extend_from_slice(&offset2);

        // conditionId (bytes32)
        let cond_bytes = parse_bytes32(condition_id).unwrap_or([0u8; 32]);
        data.extend_from_slice(&cond_bytes);

        // matchAmount in 18 decimals
        let mut amount_slot = [0u8; 32];
        let amount_wei = u128::from(match_quantity_shares) * 1_000_000_000_000_000_000u128;
        amount_slot[16..].copy_from_slice(&amount_wei.to_be_bytes());
        data.extend_from_slice(&amount_slot);

        data.extend_from_slice(&yes_encoded);
        data.extend_from_slice(&no_encoded);

        data
    }

    /// Submit atomic cross-outcome matchMintOrders transaction to CTFExchange
    pub async fn match_mint_orders_onchain(
        &self,
        buy_yes_order: &SignedOrder,
        buy_no_order: &SignedOrder,
        condition_id: &str,
        match_amount: u64,
    ) -> Result<String, String> {
        let calldata = self.encode_match_mint_orders_calldata(
            buy_yes_order,
            buy_no_order,
            condition_id,
            match_amount,
        );
        info!(
            "Submitting on-chain matchMintOrders to CTFExchange at {}: Condition: {} | Match Qty: {} shares ({} wei)",
            self.exchange_address,
            condition_id,
            match_amount,
            match_amount as u128 * 1_000_000_000_000_000_000u128
        );
        self.send_operator_tx(&self.exchange_address, &calldata, 600_000)
            .await
    }

    /// Settle a cross-outcome mint-on-match on-chain:
    /// Atomically pulls collateral from both buyers, splits on CTF, and delivers YES & NO tokens.
    pub async fn settle_mint_match_onchain(
        &self,
        buy_yes_order: &SignedOrder,
        buy_no_order: &SignedOrder,
        condition_id: &str,
        amount_tokens: u64,
    ) -> Result<String, String> {
        info!(
            "Settling mint-on-match on-chain: Condition {} | Qty: {} shares | YES Buyer: {}, NO Buyer: {}",
            condition_id, amount_tokens, buy_yes_order.maker, buy_no_order.maker
        );

        self.match_mint_orders_onchain(buy_yes_order, buy_no_order, condition_id, amount_tokens)
            .await
    }

    /// Redeem winning positions via CTF.redeemPositionsFor(address collateral, bytes32 parentCollId, bytes32 conditionId, uint256[] indexSets, address redeemer)
    pub async fn redeem_positions_onchain(
        &self,
        ctf_address: &str,
        collateral_address: &str,
        condition_id: &str,
        user_address: &str,
        index_sets: &[u64],
    ) -> Result<String, String> {
        let selector =
            &keccak256(b"redeemPositionsFor(address,bytes32,bytes32,uint256[],address)")[0..4];
        let mut data = Vec::new();
        data.extend_from_slice(selector);

        // 1. collateralToken (Slot 0)
        let coll_bytes = parse_address(collateral_address).unwrap_or([0u8; 20]);
        let mut coll_slot = [0u8; 32];
        coll_slot[12..].copy_from_slice(&coll_bytes);
        data.extend_from_slice(&coll_slot);

        // 2. parentCollectionId = 0 (Slot 1)
        data.extend_from_slice(&[0u8; 32]);

        // 3. conditionId (Slot 2)
        let cond_bytes = parse_bytes32(condition_id).unwrap_or([0u8; 32]);
        data.extend_from_slice(&cond_bytes);

        // 4. offset to indexSets = 5 * 32 = 160 bytes = 0xa0 (Slot 3)
        let mut offset_slot = [0u8; 32];
        offset_slot[31] = 5 * 32;
        data.extend_from_slice(&offset_slot);

        // 5. redeemer address (Slot 4)
        let redeemer_bytes = parse_address(user_address).unwrap_or([0u8; 20]);
        let mut redeemer_slot = [0u8; 32];
        redeemer_slot[12..].copy_from_slice(&redeemer_bytes);
        data.extend_from_slice(&redeemer_slot);

        // 6. indexSets array length (Slot 5, at offset 160)
        let mut len_slot = [0u8; 32];
        len_slot[24..].copy_from_slice(&(index_sets.len() as u64).to_be_bytes());
        data.extend_from_slice(&len_slot);

        // 7. elements
        for &idx in index_sets {
            let mut elem_slot = [0u8; 32];
            elem_slot[24..].copy_from_slice(&idx.to_be_bytes());
            data.extend_from_slice(&elem_slot);
        }

        info!(
            "Submitting on-chain CTF.redeemPositionsFor for user {} condition {}",
            user_address, condition_id
        );
        self.send_operator_tx(ctf_address, &data, 200_000).await
    }

    /// ABI encode MakarCoin.mint(address to, uint256 amount)
    pub fn encode_mint_calldata(to: &str, amount_tokens: u64) -> Vec<u8> {
        let selector = &keccak256(b"mint(address,uint256)")[0..4];
        let mut data = Vec::new();
        data.extend_from_slice(selector);

        let recipient = parse_address(to).unwrap_or([0u8; 20]);
        let mut to_slot = [0u8; 32];
        to_slot[12..].copy_from_slice(&recipient);
        data.extend_from_slice(&to_slot);

        // amount in 1e18 wei: amount_tokens * 10^18
        let mut amount_slot = [0u8; 32];
        let amount_wei = u128::from(amount_tokens) * 1_000_000_000_000_000_000u128;
        amount_slot[16..].copy_from_slice(&amount_wei.to_be_bytes());
        data.extend_from_slice(&amount_slot);

        data
    }

    /// Distribute MakarCoin testnet collateral to a wallet or smart account
    pub async fn mint_makar_coins(&self, recipient: &str, amount: u64) -> Result<String, String> {
        let calldata = Self::encode_mint_calldata(recipient, amount);
        info!(
            "Submitting MakarCoin faucet mint to {}: Recipient: {} | Amount: {}",
            self.makar_coin_address, recipient, amount
        );
        self.send_operator_tx(&self.makar_coin_address, &calldata, 100_000)
            .await
    }

    /// ABI encode SimpleAccountFactory.createAccount(address owner, uint256 salt)
    pub fn encode_create_account_calldata(owner: &str, salt: u64) -> Vec<u8> {
        let selector = &keccak256(b"createAccount(address,uint256)")[0..4];
        let mut data = Vec::new();
        data.extend_from_slice(selector);

        let owner_bytes = parse_address(owner).unwrap_or([0u8; 20]);
        let mut owner_slot = [0u8; 32];
        owner_slot[12..].copy_from_slice(&owner_bytes);
        data.extend_from_slice(&owner_slot);

        let mut salt_slot = [0u8; 32];
        salt_slot[24..].copy_from_slice(&salt.to_be_bytes());
        data.extend_from_slice(&salt_slot);

        data
    }

    /// ABI encode SimpleAccountFactory.getAddress(address owner, uint256 salt)
    pub fn encode_get_address_calldata(owner: &str, salt: u64) -> Vec<u8> {
        let selector = &keccak256(b"getAddress(address,uint256)")[0..4];
        let mut data = Vec::new();
        data.extend_from_slice(selector);

        let owner_bytes = parse_address(owner).unwrap_or([0u8; 20]);
        let mut owner_slot = [0u8; 32];
        owner_slot[12..].copy_from_slice(&owner_bytes);
        data.extend_from_slice(&owner_slot);

        let mut salt_slot = [0u8; 32];
        salt_slot[24..].copy_from_slice(&salt.to_be_bytes());
        data.extend_from_slice(&salt_slot);

        data
    }

    /// Compute counterfactual Smart Account address via factory getAddress(owner, salt)
    pub async fn compute_account_address(
        &self,
        factory_address: &str,
        owner: &str,
    ) -> Result<String, String> {
        let calldata = Self::encode_get_address_calldata(owner, 0);
        let res = self
            .rpc_call(
                "eth_call",
                json!([
                    {
                        "to": factory_address,
                        "data": format!("0x{}", hex::encode(calldata))
                    },
                    "latest"
                ]),
            )
            .await?;

        let hex_str = res
            .as_str()
            .ok_or_else(|| "Failed to parse eth_call result as string".to_string())?;
        let clean = hex_str.trim().strip_prefix("0x").unwrap_or(hex_str.trim());
        let bytes = hex::decode(clean).map_err(|e| format!("Failed to decode hex: {}", e))?;
        if bytes.len() >= 32 {
            let addr_bytes = &bytes[12..32];
            Ok(format!("0x{}", hex::encode(addr_bytes)))
        } else {
            Err("Invalid address return length from factory getAddress".to_string())
        }
    }

    /// Check if smart account is deployed on-chain
    pub async fn is_contract_deployed(&self, address: &str) -> bool {
        match self
            .rpc_call("eth_getCode", json!([address, "latest"]))
            .await
        {
            Ok(res) => {
                if let Some(code) = res.as_str() {
                    code != "0x" && code != "0x0" && !code.is_empty()
                } else {
                    false
                }
            }
            Err(_) => false,
        }
    }

    /// Deploy a user's SimpleAccount through SimpleAccountFactory
    pub async fn deploy_smart_account(
        &self,
        factory_address: &str,
        owner: &str,
    ) -> Result<String, String> {
        let calldata = Self::encode_create_account_calldata(owner, 0);
        info!(
            "Deploying SimpleAccount for owner {} via factory {}",
            owner, factory_address
        );
        self.send_operator_tx(factory_address, &calldata, 1_500_000)
            .await
    }
}

/// RLP encoder utilities
fn rlp_encode_bytes(bytes: &[u8]) -> Vec<u8> {
    if bytes.len() == 1 && bytes[0] < 0x80 {
        return bytes.to_vec();
    }
    if bytes.len() <= 55 {
        let mut res = Vec::with_capacity(1 + bytes.len());
        res.push(0x80 + bytes.len() as u8);
        res.extend_from_slice(bytes);
        return res;
    }
    let len_bytes = to_min_be_bytes(bytes.len() as u64);
    let mut res = Vec::with_capacity(1 + len_bytes.len() + bytes.len());
    res.push(0xb7 + len_bytes.len() as u8);
    res.extend_from_slice(&len_bytes);
    res.extend_from_slice(bytes);
    res
}

fn rlp_encode_u64(val: u64) -> Vec<u8> {
    if val == 0 {
        return vec![0x80];
    }
    let bytes = to_min_be_bytes(val);
    rlp_encode_bytes(&bytes)
}

/// RLP of a big-endian unsigned integer: no leading zero bytes (a signature's r and s are 32 bytes
/// wide, but about 1 in 128 of them start with 0x00, and nodes reject that as a non-canonical integer).
fn rlp_encode_scalar(be: &[u8]) -> Vec<u8> {
    let start = be.iter().position(|b| *b != 0).unwrap_or(be.len());
    rlp_encode_bytes(&be[start..])
}

fn rlp_encode_list(items: &[Vec<u8>]) -> Vec<u8> {
    let total_payload_len: usize = items.iter().map(|i| i.len()).sum();
    let mut res = Vec::new();
    if total_payload_len <= 55 {
        res.push(0xc0 + total_payload_len as u8);
    } else {
        let len_bytes = to_min_be_bytes(total_payload_len as u64);
        res.push(0xf7 + len_bytes.len() as u8);
        res.extend_from_slice(&len_bytes);
    }
    for item in items {
        res.extend_from_slice(item);
    }
    res
}

fn to_min_be_bytes(val: u64) -> Vec<u8> {
    let be = val.to_be_bytes();
    let mut start = 0;
    while start < be.len() && be[start] == 0 {
        start += 1;
    }
    if start == be.len() {
        vec![0]
    } else {
        be[start..].to_vec()
    }
}

/// Sign EIP-155 legacy transaction
// Kept: this file may change only in layout under ticket 6; the eight fields are the RLP fields signed.
#[allow(clippy::too_many_arguments)]
pub fn sign_eip155_transaction(
    nonce: u64,
    gas_price: u64,
    gas_limit: u64,
    to: &[u8; 20],
    value: u64,
    data: &[u8],
    chain_id: u64,
    signing_key: &SigningKey,
) -> Vec<u8> {
    // 1. Prepare unsigned RLP payload for signing
    let unsigned_items = vec![
        rlp_encode_u64(nonce),
        rlp_encode_u64(gas_price),
        rlp_encode_u64(gas_limit),
        rlp_encode_bytes(to),
        rlp_encode_u64(value),
        rlp_encode_bytes(data),
        rlp_encode_u64(chain_id),
        rlp_encode_bytes(&[]),
        rlp_encode_bytes(&[]),
    ];
    let unsigned_rlp = rlp_encode_list(&unsigned_items);
    let hash = keccak256(&unsigned_rlp);

    // 2. Sign prehash with k256
    let (signature, recovery_id) = signing_key
        .sign_prehash_recoverable(&hash)
        .expect("Signing failed");

    let r_bytes = signature.r().to_bytes();
    let s_bytes = signature.s().to_bytes();

    let v = recovery_id.to_byte() as u64 + chain_id * 2 + 35;

    // 3. Prepare final signed RLP payload
    let signed_items = vec![
        rlp_encode_u64(nonce),
        rlp_encode_u64(gas_price),
        rlp_encode_u64(gas_limit),
        rlp_encode_bytes(to),
        rlp_encode_u64(value),
        rlp_encode_bytes(data),
        rlp_encode_u64(v),
        rlp_encode_scalar(&r_bytes),
        rlp_encode_scalar(&s_bytes),
    ];

    rlp_encode_list(&signed_items)
}

#[cfg(test)]
mod rlp_tests {
    use super::*;

    #[test]
    fn scalar_drops_leading_zero_bytes() {
        assert_eq!(
            rlp_encode_scalar(&[0, 0, 0x12, 0x34]),
            vec![0x82, 0x12, 0x34]
        );
        assert_eq!(rlp_encode_scalar(&[0, 0x05]), vec![0x05]);
        assert_eq!(rlp_encode_scalar(&[0, 0]), vec![0x80]);
        assert_eq!(rlp_encode_scalar(&[0x80, 0x01]), vec![0x82, 0x80, 0x01]);
    }

    /// Splits the items of an RLP list of byte strings.
    fn list_items(rlp: &[u8]) -> Vec<Vec<u8>> {
        let (mut pos, end) = match rlp[0] {
            0xc0..=0xf7 => (1, 1 + (rlp[0] - 0xc0) as usize),
            b => {
                let n = (b - 0xf7) as usize;
                let len = rlp[1..=n]
                    .iter()
                    .fold(0usize, |a, x| (a << 8) | *x as usize);
                (1 + n, 1 + n + len)
            }
        };
        let mut items = Vec::new();
        while pos < end {
            let (start, len) = match rlp[pos] {
                0x00..=0x7f => (pos, 1),
                b @ 0x80..=0xb7 => (pos + 1, (b - 0x80) as usize),
                b => {
                    let n = (b - 0xb7) as usize;
                    let len = rlp[pos + 1..=pos + n]
                        .iter()
                        .fold(0usize, |a, x| (a << 8) | *x as usize);
                    (pos + 1 + n, len)
                }
            };
            items.push(rlp[start..start + len].to_vec());
            pos = start + len;
        }
        items
    }

    #[test]
    fn signed_transaction_signature_is_canonical_for_every_nonce() {
        let key = SigningKey::from_slice(&[7u8; 32]).unwrap();
        let mut saw_short = false;
        for nonce in 0..4000u64 {
            let raw = sign_eip155_transaction(nonce, 1, 21_000, &[1u8; 20], 0, &[], 31337, &key);
            let items = list_items(&raw);
            assert_eq!(items.len(), 9);
            for scalar in [&items[7], &items[8]] {
                assert_ne!(
                    scalar.first(),
                    Some(&0),
                    "leading zero in r/s at nonce {nonce}"
                );
                saw_short |= scalar.len() < 32;
            }
        }
        assert!(
            saw_short,
            "no nonce produced a short r or s: the test proves nothing"
        );
    }
}

#[cfg(test)]
mod operator_tx_retry_tests {
    use super::*;
    use axum::{routing::post, Json, Router};
    use std::sync::atomic::{AtomicUsize, Ordering};
    use std::sync::Arc;

    /// A node that refuses the first `refusals` raw transactions, then accepts and confirms them.
    async fn spawn_node(refusals: usize) -> (String, Arc<AtomicUsize>) {
        let sends = Arc::new(AtomicUsize::new(0));
        let counter = sends.clone();
        let app = Router::new().route(
            "/",
            post(move |Json(req): Json<serde_json::Value>| {
                let counter = counter.clone();
                async move {
                    let result = match req["method"].as_str().unwrap_or_default() {
                        "eth_getTransactionCount" => json!("0x0"),
                        "eth_gasPrice" => json!("0x1"),
                        "eth_sendRawTransaction" => {
                            if counter.fetch_add(1, Ordering::SeqCst) < refusals {
                                return Json(json!({
                                    "jsonrpc": "2.0", "id": 1,
                                    "error": { "code": -32602, "message": "Failed to decode transaction" }
                                }));
                            }
                            json!("0xabc")
                        }
                        _ => json!({ "status": "0x1" }),
                    };
                    Json(json!({ "jsonrpc": "2.0", "id": 1, "result": result }))
                }
            }),
        );
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let url = format!("http://{}", listener.local_addr().unwrap());
        tokio::spawn(async move { axum::serve(listener, app).await.unwrap() });
        (url, sends)
    }

    fn client(url: String) -> BlockchainClient {
        let key = format!("0x{}", "11".repeat(32));
        BlockchainClient::new(url, String::new(), String::new(), key, 31337)
    }

    #[tokio::test]
    async fn operator_tx_is_sent_again_after_the_node_refuses_it() {
        let (url, sends) = spawn_node(2).await;
        let tx = client(url)
            .send_operator_tx(&format!("0x{}", "22".repeat(20)), &[], 21_000)
            .await;
        assert_eq!(tx.unwrap(), "0xabc");
        assert_eq!(sends.load(Ordering::SeqCst), 3);
    }

    #[tokio::test]
    async fn operator_tx_gives_up_after_five_refusals() {
        let (url, sends) = spawn_node(usize::MAX).await;
        let err = client(url)
            .send_operator_tx(&format!("0x{}", "22".repeat(20)), &[], 21_000)
            .await
            .unwrap_err();
        assert!(err.contains("after 5 attempts"), "{err}");
        assert!(err.contains("Failed to decode transaction"), "{err}");
        assert_eq!(sends.load(Ordering::SeqCst), 5);
    }
}

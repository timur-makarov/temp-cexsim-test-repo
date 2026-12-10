mod testkit;

use axum::http::StatusCode;
use chrono::Utc;
use k256::ecdsa::SigningKey;
use rand::rngs::OsRng;
use reqwest::Client;
use serde_json::json;
use std::time::Duration;
use uuid::Uuid;

use market::domains::prediction_market::dto::EIP712OrderPayload;
use market::domains::prediction_market::eip712::{
    eth_address_from_key, sign_cancel_order, sign_faucet_request, sign_order_payload,
};
use market::domains::prediction_market::model::OrderSide;
use testkit::spawn_test_server_with_anvil;

/// The operator key the harness exported for the test server.
fn operator_key() -> String {
    std::env::var("OPERATOR_API_KEY").expect("harness sets OPERATOR_API_KEY")
}

struct TestAccount {
    signing_key: SigningKey,
    address: String,
}

impl TestAccount {
    fn new_random() -> Self {
        let signing_key = SigningKey::random(&mut OsRng);
        let address = eth_address_from_key(&signing_key);
        Self {
            signing_key,
            address,
        }
    }

    fn sign_order(
        &self,
        order: &EIP712OrderPayload,
        verifying_contract: &str,
        chain_id: u64,
    ) -> String {
        sign_order_payload(order, verifying_contract, chain_id, &self.signing_key).unwrap()
    }

    /// Faucet body for this account as recipient, signed by its own key.
    fn faucet_body(
        &self,
        amount: u64,
        anvil: &testkit::anvil::AnvilTestServer,
    ) -> serde_json::Value {
        let deadline = auth_deadline();
        let signature = sign_faucet_request(
            &self.address,
            amount,
            deadline,
            &anvil.addresses.ctf_exchange,
            anvil.chain_id,
            &self.signing_key,
        )
        .unwrap();
        json!({
            "recipient": self.address,
            "amount": amount,
            "deadline": deadline,
            "signature": signature,
        })
    }

    /// Cancel body for `order_id` with the given deadline, signed by this account's key.
    fn cancel_body_with_deadline(
        &self,
        order_id: &str,
        deadline: u64,
        anvil: &testkit::anvil::AnvilTestServer,
    ) -> serde_json::Value {
        let signature = sign_cancel_order(
            order_id,
            deadline,
            &anvil.addresses.ctf_exchange,
            anvil.chain_id,
            &self.signing_key,
        )
        .unwrap();
        json!({ "deadline": deadline, "signature": signature })
    }

    fn cancel_body(
        &self,
        order_id: &str,
        anvil: &testkit::anvil::AnvilTestServer,
    ) -> serde_json::Value {
        self.cancel_body_with_deadline(order_id, auth_deadline(), anvil)
    }
}

/// A deadline five minutes from now, inside the server's 10-minute window.
fn auth_deadline() -> u64 {
    (Utc::now().timestamp() + 300) as u64
}

fn create_signed_order_payload(
    account: &TestAccount,
    token_id: &str,
    side: OrderSide,
    price_bps: i64,
    quantity: i64,
    nonce: i64,
    verifying_contract: &str,
    chain_id: u64,
) -> serde_json::Value {
    let maker_amount = match side {
        OrderSide::Buy => {
            if price_bps <= 0 || quantity <= 0 {
                "0".to_string()
            } else {
                format!("{}0000000000000000", price_bps * quantity)
            }
        }
        OrderSide::Sell => {
            if quantity <= 0 {
                "0".to_string()
            } else {
                format!("{}000000000000000000", quantity)
            }
        }
    };
    let taker_amount = match side {
        OrderSide::Buy => {
            if quantity <= 0 {
                "0".to_string()
            } else {
                format!("{}000000000000000000", quantity)
            }
        }
        OrderSide::Sell => {
            if price_bps <= 0 || quantity <= 0 {
                "0".to_string()
            } else {
                format!("{}0000000000000000", price_bps * quantity)
            }
        }
    };

    let mut payload = EIP712OrderPayload {
        maker: account.address.clone(),
        taker: "0x0000000000000000000000000000000000000000".to_string(),
        token_id: token_id.to_string(),
        maker_amount,
        taker_amount,
        side,
        fee_rate_bps: 0,
        nonce,
        expiration: 9999999999,
        signature: String::new(),
    };

    let signature = account.sign_order(&payload, verifying_contract, chain_id);
    payload.signature = signature;

    serde_json::to_value(&payload).unwrap()
}

fn random_eth_address() -> String {
    let u1 = Uuid::new_v4();
    let u2 = Uuid::new_v4();
    let mut addr = [0u8; 20];
    addr[..16].copy_from_slice(u1.as_bytes());
    addr[16..20].copy_from_slice(&u2.as_bytes()[..4]);
    format!("0x{}", hex::encode(addr))
}

async fn wait_for_erc1155_balance(
    client: &market::domains::prediction_market::BlockchainClient,
    contract: &str,
    user: &str,
    token_id: &str,
    expected: f64,
) {
    for _ in 0..50 {
        let bal = client.get_erc1155_balance(contract, user, token_id).await;
        if (bal - expected).abs() < f64::EPSILON {
            return;
        }
        tokio::time::sleep(Duration::from_millis(50)).await;
    }
    let final_bal = client.get_erc1155_balance(contract, user, token_id).await;
    assert_eq!(
        final_bal, expected,
        "Timed out waiting for ERC-1155 balance on-chain"
    );
}

async fn wait_for_erc20_balance(
    client: &market::domains::prediction_market::BlockchainClient,
    contract: &str,
    user: &str,
    expected: f64,
) {
    for _ in 0..50 {
        let bal = client.get_erc20_balance(contract, user).await;
        if (bal - expected).abs() < f64::EPSILON {
            return;
        }
        tokio::time::sleep(Duration::from_millis(50)).await;
    }
    let final_bal = client.get_erc20_balance(contract, user).await;
    assert_eq!(
        final_bal, expected,
        "Timed out waiting for ERC-20 balance on-chain"
    );
}

#[tokio::test]
async fn test_faucet_minting_endpoint() {
    let (base_url, anvil, _pool) = spawn_test_server_with_anvil().await;
    let client = Client::new();

    let account = TestAccount::new_random();
    let recipient = account.address.clone();
    let faucet_payload = account.faucet_body(1000, &anvil);

    let res = client
        .post(format!("{}/api/v1/prediction-markets/faucet", base_url))
        .json(&faucet_payload)
        .send()
        .await
        .unwrap();

    assert_eq!(res.status(), StatusCode::OK);
    let body: serde_json::Value = res.json().await.unwrap();
    assert_eq!(body["recipient"], recipient);
    assert_eq!(body["amount"], 1000);
    assert!(body["tx_hash"].as_str().unwrap().starts_with("0x"));

    // Verify on-chain ERC-20 collateral balance in MakarCoin contract
    tokio::time::sleep(Duration::from_millis(50)).await;
    let onchain_bal = anvil
        .blockchain_client
        .get_erc20_balance(&anvil.addresses.makar_coin, &recipient)
        .await;
    assert_eq!(
        onchain_bal, 1000.0,
        "Recipient must have exactly 1000.0 MakarCoins on-chain"
    );
}

#[tokio::test]
async fn test_smart_account_deployment_endpoint() {
    let (base_url, anvil, _pool) = spawn_test_server_with_anvil().await;
    let client = Client::new();

    let owner = TestAccount::new_random();

    let deploy_res = client
        .post(format!(
            "{}/api/v1/prediction-markets/account/deploy",
            base_url
        ))
        .json(&json!({ "owner": owner.address }))
        .send()
        .await
        .unwrap();

    if deploy_res.status() != StatusCode::OK {
        let status = deploy_res.status();
        let body = deploy_res.text().await.unwrap();
        panic!("deploy_account endpoint returned {}: {}", status, body);
    }
    let body: serde_json::Value = deploy_res.json().await.unwrap();
    let account = body["account"].as_str().unwrap();
    assert!(account.starts_with("0x"));
    assert!(body["tx_hash"].as_str().unwrap().starts_with("0x"));

    // Verify on-chain code existence
    let is_deployed = anvil.blockchain_client.is_contract_deployed(account).await;
    assert!(is_deployed, "Smart Account should be deployed on-chain");
}

#[tokio::test]
async fn test_prediction_market_lifecycle() {
    let (base_url, anvil, _pool) = spawn_test_server_with_anvil().await;
    let client = Client::new();

    let maker = TestAccount::new_random();
    let taker = TestAccount::new_random();

    // Fund maker and taker with MakarCoin collateral on-chain
    for u in [&maker, &taker] {
        let res = client
            .post(format!("{}/api/v1/prediction-markets/faucet", base_url))
            .json(&u.faucet_body(1000, &anvil))
            .send()
            .await
            .unwrap();
        assert_eq!(res.status(), StatusCode::OK);
    }
    tokio::time::sleep(Duration::from_millis(50)).await;

    // 1. Create a binary prediction market (derives canonical condition and outcome token IDs on-chain)
    let question_id = format!("0x{}", hex::encode(Uuid::new_v4().as_bytes()));
    let create_market_payload = json!({
        "title": "Will Ethereum hit $5,000 in 2026?",
        "category": "Crypto",
        "description": "Resolves YES if ETH/USD reaches $5,000 on Binance before Dec 31, 2026.",
        "oracle_address": anvil.addresses.test_oracle,
        "question_id": question_id,
        "end_date": Utc::now().to_rfc3339()
    });

    let res = client
        .post(format!("{}/api/v1/prediction-markets", base_url))
        .json(&create_market_payload)
        .send()
        .await
        .unwrap();

    assert_eq!(res.status(), StatusCode::CREATED);
    let market_body: serde_json::Value = res.json().await.unwrap();
    let market_id = market_body["id"].as_str().unwrap().to_string();
    let yes_token_id = market_body["yes_token_id"].as_str().unwrap().to_string();
    let no_token_id = market_body["no_token_id"].as_str().unwrap().to_string();
    let _condition_id = market_body["condition_id"].as_str().unwrap().to_string();

    assert_eq!(market_body["title"], "Will Ethereum hit $5,000 in 2026?");
    assert_eq!(market_body["status"], "OPEN");
    assert!(yes_token_id.starts_with("0x"));
    assert!(no_token_id.starts_with("0x"));

    // 2. List prediction markets
    let list_res = client
        .get(format!("{}/api/v1/prediction-markets", base_url))
        .send()
        .await
        .unwrap();

    assert_eq!(list_res.status(), StatusCode::OK);
    let markets_list: Vec<serde_json::Value> = list_res.json().await.unwrap();
    assert!(!markets_list.is_empty());

    // 3. Place resting BUY YES order in CLOB with real EIP-712 signature
    let buy_order_payload = json!({
        "market_id": market_id,
        "price_bps": 64, // 64 cents
        "quantity": 100, // 100 shares
        "order": create_signed_order_payload(&maker, &yes_token_id, OrderSide::Buy, 64, 100, 101, &anvil.addresses.ctf_exchange, anvil.chain_id)
    });

    let order_res = client
        .post(format!("{}/api/v1/prediction-markets/orders", base_url))
        .json(&buy_order_payload)
        .send()
        .await
        .unwrap();

    if order_res.status() != StatusCode::CREATED {
        let status = order_res.status();
        let body = order_res.text().await.unwrap();
        panic!("Order placement failed with status {}: {}", status, body);
    }
    let order_body: serde_json::Value = order_res.json().await.unwrap();
    assert_eq!(order_body["status"], "OPEN");
    assert_eq!(order_body["price_bps"], 64);

    // 4. Query orderbook depth
    let depth_res = client
        .get(format!(
            "{}/api/v1/prediction-markets/{}/orderbook",
            base_url, yes_token_id
        ))
        .send()
        .await
        .unwrap();

    assert_eq!(depth_res.status(), StatusCode::OK);
    let depth_body: serde_json::Value = depth_res.json().await.unwrap();
    assert_eq!(depth_body["bids"].as_array().unwrap().len(), 1);
    assert_eq!(depth_body["bids"][0]["price_bps"], 64);
    assert_eq!(depth_body["bids"][0]["quantity"], 100);

    // 5. Match with an incoming crossing BUY NO order (64¢ + 36¢ = 100¢)
    let buy_no_order_payload = json!({
        "market_id": market_id,
        "price_bps": 36, // 36 cents (crosses with 64 cents YES bid)
        "quantity": 100, // 100 shares
        "order": create_signed_order_payload(&taker, &no_token_id, OrderSide::Buy, 36, 100, 102, &anvil.addresses.ctf_exchange, anvil.chain_id)
    });

    let match_res = client
        .post(format!("{}/api/v1/prediction-markets/orders", base_url))
        .json(&buy_no_order_payload)
        .send()
        .await
        .unwrap();

    assert_eq!(match_res.status(), StatusCode::CREATED);
    let match_body: serde_json::Value = match_res.json().await.unwrap();
    assert_eq!(match_body["status"], "FILLED");

    // 6. Verify on-chain outcome token delivery
    wait_for_erc1155_balance(
        &anvil.blockchain_client,
        &anvil.addresses.conditional_tokens,
        &maker.address,
        &yes_token_id,
        100.0,
    )
    .await;

    wait_for_erc1155_balance(
        &anvil.blockchain_client,
        &anvil.addresses.conditional_tokens,
        &taker.address,
        &no_token_id,
        100.0,
    )
    .await;
}

#[tokio::test]
async fn test_cross_outcome_mint_on_match_blockchain_verification() {
    let (base_url, anvil, _pool) = spawn_test_server_with_anvil().await;
    let client = Client::new();

    let user_yes = TestAccount::new_random();
    let user_no = TestAccount::new_random();

    // 1. Faucet mint 1000 MakarCoins to both users on-chain
    for u in [&user_yes, &user_no] {
        let res = client
            .post(format!("{}/api/v1/prediction-markets/faucet", base_url))
            .json(&u.faucet_body(1000, &anvil))
            .send()
            .await
            .unwrap();
        assert_eq!(res.status(), StatusCode::OK);
    }

    tokio::time::sleep(Duration::from_millis(50)).await;
    assert_eq!(
        anvil
            .blockchain_client
            .get_erc20_balance(&anvil.addresses.makar_coin, &user_yes.address)
            .await,
        1000.0
    );
    assert_eq!(
        anvil
            .blockchain_client
            .get_erc20_balance(&anvil.addresses.makar_coin, &user_no.address)
            .await,
        1000.0
    );

    // 2. Create binary market with canonical token derivation
    let question_id = format!("0x{}", hex::encode(Uuid::new_v4().as_bytes()));
    let create_res = client
        .post(format!("{}/api/v1/prediction-markets", base_url))
        .json(&json!({
            "title": "Will Bitcoin exceed $150k in 2026?",
            "category": "Crypto",
            "description": "Resolves YES if BTC exceeds $150k.",
            "oracle_address": anvil.addresses.test_oracle,
            "question_id": question_id,
            "end_date": Utc::now().to_rfc3339()
        }))
        .send()
        .await
        .unwrap();
    assert_eq!(create_res.status(), StatusCode::CREATED);
    let market: serde_json::Value = create_res.json().await.unwrap();
    let market_id = market["id"].as_str().unwrap();
    let yes_token_id = market["yes_token_id"].as_str().unwrap().to_string();
    let no_token_id = market["no_token_id"].as_str().unwrap().to_string();
    let condition_id = market["condition_id"].as_str().unwrap().to_string();

    // 3. User 1 places resting BUY YES @ 60¢ (100 shares = 60 MKR collateral)
    let buy_yes_res = client
        .post(format!("{}/api/v1/prediction-markets/orders", base_url))
        .json(&json!({
            "market_id": market_id,
            "price_bps": 60,
            "quantity": 100,
            "order": create_signed_order_payload(&user_yes, &yes_token_id, OrderSide::Buy, 60, 100, 201, &anvil.addresses.ctf_exchange, anvil.chain_id)
        }))
        .send()
        .await
        .unwrap();
    assert_eq!(buy_yes_res.status(), StatusCode::CREATED);
    let order_yes: serde_json::Value = buy_yes_res.json().await.unwrap();
    let _order_yes_id = order_yes["id"].as_str().unwrap();
    assert_eq!(order_yes["status"], "OPEN");

    // 4. User 2 places crossing BUY NO @ 40¢ (100 shares = 40 MKR collateral)
    let buy_no_res = client
        .post(format!("{}/api/v1/prediction-markets/orders", base_url))
        .json(&json!({
            "market_id": market_id,
            "price_bps": 40,
            "quantity": 100,
            "order": create_signed_order_payload(&user_no, &no_token_id, OrderSide::Buy, 40, 100, 202, &anvil.addresses.ctf_exchange, anvil.chain_id)
        }))
        .send()
        .await
        .unwrap();
    assert_eq!(buy_no_res.status(), StatusCode::CREATED);
    let order_no: serde_json::Value = buy_no_res.json().await.unwrap();
    assert_eq!(order_no["status"], "FILLED");

    // 5. Verify outcome token delivery
    wait_for_erc1155_balance(
        &anvil.blockchain_client,
        &anvil.addresses.conditional_tokens,
        &user_yes.address,
        &yes_token_id,
        100.0,
    )
    .await;

    wait_for_erc1155_balance(
        &anvil.blockchain_client,
        &anvil.addresses.conditional_tokens,
        &user_no.address,
        &no_token_id,
        100.0,
    )
    .await;

    // 6. Verify collateral balance deductions
    wait_for_erc20_balance(
        &anvil.blockchain_client,
        &anvil.addresses.makar_coin,
        &user_yes.address,
        940.0,
    )
    .await;

    wait_for_erc20_balance(
        &anvil.blockchain_client,
        &anvil.addresses.makar_coin,
        &user_no.address,
        960.0,
    )
    .await;

    // 7. Resolve market on-chain to YES
    let resolve_res = client
        .post(format!(
            "{}/api/v1/prediction-markets/{}/resolve",
            base_url, market_id
        ))
        .header("X-Operator-Key", operator_key())
        .json(&json!({ "outcome": "YES" }))
        .send()
        .await
        .unwrap();
    assert_eq!(resolve_res.status(), StatusCode::OK);

    // 8. User YES redeems winning positions on-chain
    let redeem_res = client
        .post(format!(
            "{}/api/v1/prediction-markets/positions/redeem",
            base_url
        ))
        .json(&json!({
            "condition_id": condition_id,
            "user_address": user_yes.address,
            "index_sets": [1, 2]
        }))
        .send()
        .await
        .unwrap();
    assert_eq!(redeem_res.status(), StatusCode::OK);

    // 9. Verify 100 MKR returned to User YES (940 + 100 = 1040 MKR)
    wait_for_erc20_balance(
        &anvil.blockchain_client,
        &anvil.addresses.makar_coin,
        &user_yes.address,
        1040.0,
    )
    .await;
}

#[tokio::test]
async fn test_user_orders_and_cancellation() {
    let (base_url, anvil, _pool) = spawn_test_server_with_anvil().await;
    let client = Client::new();

    let maker = TestAccount::new_random();

    // Fund maker with MakarCoin collateral
    let _ = client
        .post(format!("{}/api/v1/prediction-markets/faucet", base_url))
        .json(&maker.faucet_body(1000, &anvil))
        .send()
        .await
        .unwrap();
    tokio::time::sleep(Duration::from_millis(50)).await;

    let question_id = format!("0x{}", hex::encode(Uuid::new_v4().as_bytes()));
    let create_res = client
        .post(format!("{}/api/v1/prediction-markets", base_url))
        .json(&json!({
            "title": "Cancellation Test Market",
            "category": "Testing",
            "description": "Market for testing order cancellation",
            "oracle_address": anvil.addresses.test_oracle,
            "question_id": question_id,
            "end_date": Utc::now().to_rfc3339()
        }))
        .send()
        .await
        .unwrap();
    let market: serde_json::Value = create_res.json().await.unwrap();
    let market_id = market["id"].as_str().unwrap();
    let yes_token_id = market["yes_token_id"].as_str().unwrap();

    // 1. Place an open order with real signature
    let order_payload = json!({
        "market_id": market_id,
        "price_bps": 50,
        "quantity": 200,
        "order": create_signed_order_payload(&maker, yes_token_id, OrderSide::Buy, 50, 200, 301, &anvil.addresses.ctf_exchange, anvil.chain_id)
    });

    let res = client
        .post(format!("{}/api/v1/prediction-markets/orders", base_url))
        .json(&order_payload)
        .send()
        .await
        .unwrap();

    assert_eq!(res.status(), StatusCode::CREATED);
    let created_order: serde_json::Value = res.json().await.unwrap();
    let order_id = created_order["id"].as_str().unwrap();

    // 2. Query user orders
    let user_orders_res = client
        .get(format!(
            "{}/api/v1/prediction-markets/users/{}/orders",
            base_url, maker.address
        ))
        .send()
        .await
        .unwrap();
    let orders: Vec<serde_json::Value> = user_orders_res.json().await.unwrap();
    assert_eq!(orders.len(), 1);

    // 3. Cancel order
    let cancel_res = client
        .post(format!(
            "{}/api/v1/prediction-markets/orders/{}/cancel",
            base_url, order_id
        ))
        .json(&maker.cancel_body(order_id, &anvil))
        .send()
        .await
        .unwrap();
    assert_eq!(cancel_res.status(), StatusCode::OK);

    // 4. Verify order is CANCELLED in DB
    let user_orders_after = client
        .get(format!(
            "{}/api/v1/prediction-markets/users/{}/orders",
            base_url, maker.address
        ))
        .send()
        .await
        .unwrap()
        .json::<Vec<serde_json::Value>>()
        .await
        .unwrap();
    assert_eq!(user_orders_after[0]["status"], "CANCELLED");
}

#[tokio::test]
async fn test_resting_order_match_fill_sync() {
    let (base_url, anvil, _pool) = spawn_test_server_with_anvil().await;
    let client = Client::new();

    let maker = TestAccount::new_random();
    let taker = TestAccount::new_random();

    // Fund maker and taker with MakarCoin collateral
    for u in [&maker, &taker] {
        let _ = client
            .post(format!("{}/api/v1/prediction-markets/faucet", base_url))
            .json(&u.faucet_body(1000, &anvil))
            .send()
            .await
            .unwrap();
    }
    tokio::time::sleep(Duration::from_millis(50)).await;

    // Create binary market
    let question_id = format!("0x{}", hex::encode(Uuid::new_v4().as_bytes()));
    let create_res = client
        .post(format!("{}/api/v1/prediction-markets", base_url))
        .json(&json!({
            "title": "Resting Fill Sync Test Market",
            "category": "Testing",
            "description": "Market for testing resting fill sync",
            "oracle_address": anvil.addresses.test_oracle,
            "question_id": question_id,
            "end_date": Utc::now().to_rfc3339()
        }))
        .send()
        .await
        .unwrap();
    let market: serde_json::Value = create_res.json().await.unwrap();
    let market_id = market["id"].as_str().unwrap();
    let yes_token_id = market["yes_token_id"].as_str().unwrap();
    let no_token_id = market["no_token_id"].as_str().unwrap();

    // 1. Place resting BUY YES order for 100 shares @ 50¢
    let resting_buy = json!({
        "market_id": market_id,
        "price_bps": 50,
        "quantity": 100,
        "order": create_signed_order_payload(&maker, yes_token_id, OrderSide::Buy, 50, 100, 401, &anvil.addresses.ctf_exchange, anvil.chain_id)
    });

    let res1 = client
        .post(format!("{}/api/v1/prediction-markets/orders", base_url))
        .json(&resting_buy)
        .send()
        .await
        .unwrap();
    assert_eq!(res1.status(), StatusCode::CREATED);
    let maker_order: serde_json::Value = res1.json().await.unwrap();
    let maker_order_id = maker_order["id"].as_str().unwrap();

    // 2. Incoming BUY NO order for 40 shares @ 50¢ (crossing match with YES @ 50¢)
    let crossing_buy_no = json!({
        "market_id": market_id,
        "price_bps": 50,
        "quantity": 40,
        "order": create_signed_order_payload(&taker, no_token_id, OrderSide::Buy, 50, 40, 402, &anvil.addresses.ctf_exchange, anvil.chain_id)
    });

    let res2 = client
        .post(format!("{}/api/v1/prediction-markets/orders", base_url))
        .json(&crossing_buy_no)
        .send()
        .await
        .unwrap();
    assert_eq!(res2.status(), StatusCode::CREATED);

    // 3. Verify maker order in DB is updated to PARTIALLY_FILLED with filled_quantity = 40
    let user_orders_res = client
        .get(format!(
            "{}/api/v1/prediction-markets/users/{}/orders",
            base_url, maker.address
        ))
        .send()
        .await
        .unwrap();
    let orders: Vec<serde_json::Value> = user_orders_res.json().await.unwrap();
    let matched_maker = orders.iter().find(|o| o["id"] == maker_order_id).unwrap();
    assert_eq!(matched_maker["status"], "PARTIALLY_FILLED");
    assert_eq!(matched_maker["filled_quantity"], 40);

    // 4. Verify remaining orderbook depth shows remaining 60 shares
    let depth_res = client
        .get(format!(
            "{}/api/v1/prediction-markets/{}/orderbook",
            base_url, yes_token_id
        ))
        .send()
        .await
        .unwrap();
    let depth_body: serde_json::Value = depth_res.json().await.unwrap();
    assert_eq!(depth_body["bids"][0]["quantity"], 60);
}

#[tokio::test]
async fn test_market_group_resolution_and_flush() {
    let (base_url, anvil, _pool) = spawn_test_server_with_anvil().await;
    let client = Client::new();

    let maker = TestAccount::new_random();

    // Fund maker with MakarCoin collateral
    let _ = client
        .post(format!("{}/api/v1/prediction-markets/faucet", base_url))
        .json(&maker.faucet_body(1000, &anvil))
        .send()
        .await
        .unwrap();
    tokio::time::sleep(Duration::from_millis(50)).await;

    // 1. Create a market group
    let group_payload = json!({
        "market_id": format!("group-{}", Uuid::new_v4().simple()),
        "title": "Oscar Best Picture 2026",
        "category": "Entertainment",
        "description": "Mutually exclusive movie winner.",
        "candidates": [
            {
                "name": "Movie A",
                "question_id": format!("0x{}", hex::encode(Uuid::new_v4().as_bytes())),
                "condition_id": "",
                "yes_token_id": "",
                "no_token_id": ""
            },
            {
                "name": "Movie B",
                "question_id": format!("0x{}", hex::encode(Uuid::new_v4().as_bytes())),
                "condition_id": "",
                "yes_token_id": "",
                "no_token_id": ""
            }
        ]
    });

    let res = client
        .post(format!("{}/api/v1/prediction-markets/groups", base_url))
        .json(&group_payload)
        .send()
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::CREATED);
    let group_body: serde_json::Value = res.json().await.unwrap();
    let group_id = group_body["id"].as_str().unwrap();
    let cand_a_id = group_body["candidates"][0]["id"].as_str().unwrap();
    let cand_a_yes = group_body["candidates"][0]["yes_token_id"]
        .as_str()
        .unwrap();

    // 2. Place resting order in Movie A's YES token
    let order_payload = json!({
        "market_id": group_id,
        "price_bps": 70,
        "quantity": 50,
        "order": create_signed_order_payload(&maker, cand_a_yes, OrderSide::Buy, 70, 50, 501, &anvil.addresses.ctf_exchange, anvil.chain_id)
    });
    client
        .post(format!("{}/api/v1/prediction-markets/orders", base_url))
        .json(&order_payload)
        .send()
        .await
        .unwrap();

    // 3. Resolve group to Movie A on-chain
    let resolve_res = client
        .post(format!(
            "{}/api/v1/prediction-markets/groups/{}/resolve",
            base_url, group_id
        ))
        .header("X-Operator-Key", operator_key())
        .json(&json!({
            "winning_candidate_id": cand_a_id
        }))
        .send()
        .await
        .unwrap();
    assert_eq!(resolve_res.status(), StatusCode::OK);

    // 4. Verify Movie A's orderbook is flushed
    let depth_res = client
        .get(format!(
            "{}/api/v1/prediction-markets/{}/orderbook",
            base_url, cand_a_yes
        ))
        .send()
        .await
        .unwrap();
    let depth_body: serde_json::Value = depth_res.json().await.unwrap();
    assert_eq!(depth_body["bids"].as_array().unwrap().len(), 0);

    // 5. Verify that placing a new order on resolved market group fails with 400 Bad Request
    let post_res = client
        .post(format!("{}/api/v1/prediction-markets/orders", base_url))
        .json(&order_payload)
        .send()
        .await
        .unwrap();
    assert_eq!(
        post_res.status(),
        StatusCode::BAD_REQUEST,
        "Trading on resolved market should return 400 Bad Request"
    );
}

#[tokio::test]
async fn test_user_balances_endpoint() {
    let (base_url, anvil, _pool) = spawn_test_server_with_anvil().await;
    let client = Client::new();

    let user = TestAccount::new_random();
    let user_addr = user.address.clone();

    // 1. Mint 1,000 MakarCoins to newly generated user address
    let faucet_res = client
        .post(format!("{}/api/v1/prediction-markets/faucet", base_url))
        .json(&user.faucet_body(1000, &anvil))
        .send()
        .await
        .unwrap();
    assert_eq!(faucet_res.status(), StatusCode::OK);

    tokio::time::sleep(Duration::from_millis(50)).await;

    // 2. Query user balances via API and assert against on-chain balance
    let res = client
        .get(format!(
            "{}/api/v1/prediction-markets/users/{}/balances",
            base_url, user_addr
        ))
        .send()
        .await
        .unwrap();

    assert_eq!(res.status(), StatusCode::OK);
    let body: serde_json::Value = res.json().await.unwrap();
    assert_eq!(body["address"], user_addr);
    assert_eq!(body["collateral_balance"], 1000.0);

    let onchain_bal = anvil
        .blockchain_client
        .get_erc20_balance(&anvil.addresses.makar_coin, &user_addr)
        .await;
    assert_eq!(onchain_bal, 1000.0);
}

#[tokio::test]
async fn test_cross_outcome_partial_fill_and_subsequent_sweep() {
    let (base_url, anvil, _pool) = spawn_test_server_with_anvil().await;
    let client = Client::new();

    let user1 = TestAccount::new_random();
    let user2 = TestAccount::new_random();
    let user3 = TestAccount::new_random();

    for u in [&user1, &user2, &user3] {
        let _ = client
            .post(format!("{}/api/v1/prediction-markets/faucet", base_url))
            .json(&u.faucet_body(1000, &anvil))
            .send()
            .await
            .unwrap();
    }
    tokio::time::sleep(Duration::from_millis(50)).await;

    // 1. Create binary market
    let question_id = format!("0x{}", hex::encode(Uuid::new_v4().as_bytes()));
    let create_res = client
        .post(format!("{}/api/v1/prediction-markets", base_url))
        .json(&json!({
            "title": "Will Space-X reach Mars in 2026?",
            "category": "Science",
            "description": "Prediction test market",
            "oracle_address": anvil.addresses.test_oracle,
            "question_id": question_id,
            "end_date": Utc::now().to_rfc3339()
        }))
        .send()
        .await
        .unwrap();
    let market: serde_json::Value = create_res.json().await.unwrap();
    let market_id = market["id"].as_str().unwrap();
    let yes_token_id = market["yes_token_id"].as_str().unwrap();
    let no_token_id = market["no_token_id"].as_str().unwrap();

    // 2. User 1 places resting BUY YES @ 55¢ for 100 shares
    let res1 = client
        .post(format!("{}/api/v1/prediction-markets/orders", base_url))
        .json(&json!({
            "market_id": market_id,
            "price_bps": 55,
            "quantity": 100,
            "order": create_signed_order_payload(&user1, yes_token_id, OrderSide::Buy, 55, 100, 601, &anvil.addresses.ctf_exchange, anvil.chain_id)
        }))
        .send()
        .await
        .unwrap();
    let order1: serde_json::Value = res1.json().await.unwrap();
    let order1_id = order1["id"].as_str().unwrap();

    // 3. User 2 places BUY NO @ 50¢ for 40 shares (55 + 50 = 105 >= 100)
    let res2 = client
        .post(format!("{}/api/v1/prediction-markets/orders", base_url))
        .json(&json!({
            "market_id": market_id,
            "price_bps": 50,
            "quantity": 40,
            "order": create_signed_order_payload(&user2, no_token_id, OrderSide::Buy, 50, 40, 602, &anvil.addresses.ctf_exchange, anvil.chain_id)
        }))
        .send()
        .await
        .unwrap();
    let order2: serde_json::Value = res2.json().await.unwrap();
    assert_eq!(order2["status"], "FILLED");
    assert_eq!(order2["filled_quantity"], 40);

    // Verify User 1 order in DB is PARTIALLY_FILLED with 40 shares filled
    let user1_orders = client
        .get(format!(
            "{}/api/v1/prediction-markets/users/{}/orders",
            base_url, user1.address
        ))
        .send()
        .await
        .unwrap()
        .json::<Vec<serde_json::Value>>()
        .await
        .unwrap();
    let o1_matched = user1_orders.iter().find(|o| o["id"] == order1_id).unwrap();
    assert_eq!(o1_matched["status"], "PARTIALLY_FILLED");
    assert_eq!(o1_matched["filled_quantity"], 40);

    // 4. User 3 places BUY NO @ 50¢ for remaining 60 shares
    let res3 = client
        .post(format!("{}/api/v1/prediction-markets/orders", base_url))
        .json(&json!({
            "market_id": market_id,
            "price_bps": 50,
            "quantity": 60,
            "order": create_signed_order_payload(&user3, no_token_id, OrderSide::Buy, 50, 60, 603, &anvil.addresses.ctf_exchange, anvil.chain_id)
        }))
        .send()
        .await
        .unwrap();
    let order3: serde_json::Value = res3.json().await.unwrap();
    assert_eq!(order3["status"], "FILLED");
    assert_eq!(order3["filled_quantity"], 60);

    // Verify User 1 order in DB is now FILLED with 100 shares filled
    let user1_orders_final = client
        .get(format!(
            "{}/api/v1/prediction-markets/users/{}/orders",
            base_url, user1.address
        ))
        .send()
        .await
        .unwrap()
        .json::<Vec<serde_json::Value>>()
        .await
        .unwrap();
    let o1_final = user1_orders_final
        .iter()
        .find(|o| o["id"] == order1_id)
        .unwrap();
    assert_eq!(o1_final["status"], "FILLED");
    assert_eq!(o1_final["filled_quantity"], 100);

    // Verify YES depth is now 0
    let depth_final = client
        .get(format!(
            "{}/api/v1/prediction-markets/{}/orderbook",
            base_url, yes_token_id
        ))
        .send()
        .await
        .unwrap()
        .json::<serde_json::Value>()
        .await
        .unwrap();
    assert_eq!(depth_final["bids"].as_array().unwrap().len(), 0);
}

#[tokio::test]
async fn test_insufficient_collateral_rejection() {
    let (base_url, anvil, _pool) = spawn_test_server_with_anvil().await;
    let client = Client::new();

    let uncollateralized_user = TestAccount::new_random();

    // User attempts to place BUY order with 0 MakarCoin balance
    let res = client
        .post(format!("{}/api/v1/prediction-markets/orders", base_url))
        .json(&json!({
            "market_id": Uuid::new_v4().to_string(),
            "price_bps": 60,
            "quantity": 100,
            "order": create_signed_order_payload(&uncollateralized_user, "0x11223344556677889900aabbccddeeff11223344556677889900aabbccddeeff", OrderSide::Buy, 60, 100, 701, &anvil.addresses.ctf_exchange, anvil.chain_id)
        }))
        .send()
        .await
        .unwrap();

    assert_eq!(
        res.status(),
        StatusCode::BAD_REQUEST,
        "Order without MakarCoin collateral must be rejected with 400 Bad Request"
    );
    let body: serde_json::Value = res.json().await.unwrap();
    assert!(
        body["error"]
            .as_str()
            .unwrap()
            .contains("Insufficient MakarCoin balance"),
        "Expected insufficient balance error message, got: {:?}",
        body
    );
}

#[tokio::test]
async fn test_create_and_list_market_group() {
    let (base_url, _anvil, _pool) = spawn_test_server_with_anvil().await;
    let client = Client::new();

    // 1. Validation check: Cannot create market group with < 2 candidates
    let invalid_group_payload = json!({
        "title": "Invalid Group",
        "category": "Politics",
        "description": "Too few candidates",
        "candidates": [
            { "name": "Candidate Solo" }
        ]
    });

    let res_invalid = client
        .post(format!("{}/api/v1/prediction-markets/groups", base_url))
        .json(&invalid_group_payload)
        .send()
        .await
        .unwrap();

    assert_eq!(res_invalid.status(), StatusCode::BAD_REQUEST);

    // 2. Successful creation of market group with 3 candidates
    let valid_group_payload = json!({
        "title": "2028 US Presidential Election",
        "category": "Politics",
        "description": "Who will win the 2028 US Presidential Election?",
        "candidates": [
            { "name": "JD Vance" },
            { "name": "Gavin Newsom" },
            { "name": "Kamala Harris" }
        ]
    });

    let res_create = client
        .post(format!("{}/api/v1/prediction-markets/groups", base_url))
        .json(&valid_group_payload)
        .send()
        .await
        .unwrap();

    assert_eq!(res_create.status(), StatusCode::CREATED);
    let created_group: serde_json::Value = res_create.json().await.unwrap();
    assert_eq!(created_group["title"], "2028 US Presidential Election");
    assert_eq!(created_group["category"], "Politics");
    assert_eq!(created_group["status"], "OPEN");
    assert!(created_group["market_id"]
        .as_str()
        .unwrap()
        .starts_with("pmg-"));

    let candidates = created_group["candidates"].as_array().unwrap();
    assert_eq!(candidates.len(), 3);
    for cand in candidates {
        assert!(cand["id"].is_string());
        assert!(cand["yes_token_id"].as_str().unwrap().starts_with("0x"));
        assert!(cand["no_token_id"].as_str().unwrap().starts_with("0x"));
        assert!(cand["condition_id"].as_str().unwrap().starts_with("0x"));
    }

    // 3. List market groups to ensure it appears
    let res_list = client
        .get(format!("{}/api/v1/prediction-markets/groups", base_url))
        .send()
        .await
        .unwrap();

    assert_eq!(res_list.status(), StatusCode::OK);
    let group_list: Vec<serde_json::Value> = res_list.json().await.unwrap();
    assert!(group_list.iter().any(|g| g["id"] == created_group["id"]));
}

#[tokio::test]
async fn test_market_group_full_trading_and_settlement_lifecycle() {
    let (base_url, anvil, _pool) = spawn_test_server_with_anvil().await;
    let client = Client::new();

    let user_a = TestAccount::new_random();
    let user_b = TestAccount::new_random();
    let user_c = TestAccount::new_random();
    let user_d = TestAccount::new_random();

    // 1. Fund users with 1,000 MakarCoins on-chain
    for u in [&user_a, &user_b, &user_c, &user_d] {
        let res = client
            .post(format!("{}/api/v1/prediction-markets/faucet", base_url))
            .json(&u.faucet_body(1000, &anvil))
            .send()
            .await
            .unwrap();
        assert_eq!(res.status(), StatusCode::OK);
    }
    tokio::time::sleep(Duration::from_millis(50)).await;

    // 2. Create Market Group with 3 candidates
    let group_payload = json!({
        "market_id": format!("pmg-{}", Uuid::new_v4().simple()),
        "title": "2026 World Cup Winner",
        "category": "Sports",
        "description": "Who will win the FIFA World Cup 2026?",
        "candidates": [
            { "name": "Brazil" },
            { "name": "France" },
            { "name": "Argentina" }
        ]
    });

    let res_create = client
        .post(format!("{}/api/v1/prediction-markets/groups", base_url))
        .json(&group_payload)
        .send()
        .await
        .unwrap();
    assert_eq!(res_create.status(), StatusCode::CREATED);
    let group: serde_json::Value = res_create.json().await.unwrap();
    let group_id = group["id"].as_str().unwrap();
    let candidates = group["candidates"].as_array().unwrap();

    let brazil = &candidates[0];
    let brazil_id = brazil["id"].as_str().unwrap();
    let brazil_yes = brazil["yes_token_id"].as_str().unwrap().to_string();
    let brazil_no = brazil["no_token_id"].as_str().unwrap().to_string();
    let brazil_condition = brazil["condition_id"].as_str().unwrap().to_string();

    let argentina = &candidates[2];
    let argentina_yes = argentina["yes_token_id"].as_str().unwrap().to_string();
    let argentina_no = argentina["no_token_id"].as_str().unwrap().to_string();
    let argentina_condition = argentina["condition_id"].as_str().unwrap().to_string();

    // 3. User A places resting BUY YES @ 70¢ for 100 shares (70 MKR collateral) on Brazil
    let buy_yes_res = client
        .post(format!("{}/api/v1/prediction-markets/orders", base_url))
        .json(&json!({
            "market_id": group_id,
            "price_bps": 70,
            "quantity": 100,
            "order": create_signed_order_payload(&user_a, &brazil_yes, OrderSide::Buy, 70, 100, 801, &anvil.addresses.ctf_exchange, anvil.chain_id)
        }))
        .send()
        .await
        .unwrap();
    assert_eq!(buy_yes_res.status(), StatusCode::CREATED);
    let order_a: serde_json::Value = buy_yes_res.json().await.unwrap();
    assert_eq!(order_a["status"], "OPEN");

    // 4. User B places crossing BUY NO @ 30¢ for 100 shares (30 MKR collateral) on Brazil
    let buy_no_res = client
        .post(format!("{}/api/v1/prediction-markets/orders", base_url))
        .json(&json!({
            "market_id": group_id,
            "price_bps": 30,
            "quantity": 100,
            "order": create_signed_order_payload(&user_b, &brazil_no, OrderSide::Buy, 30, 100, 802, &anvil.addresses.ctf_exchange, anvil.chain_id)
        }))
        .send()
        .await
        .unwrap();
    assert_eq!(buy_no_res.status(), StatusCode::CREATED);
    let order_b: serde_json::Value = buy_no_res.json().await.unwrap();
    assert_eq!(order_b["status"], "FILLED");

    // 5. User C places resting BUY NO @ 80¢ for 50 shares on Argentina (Candidate 3)
    let buy_arg_no = client
        .post(format!("{}/api/v1/prediction-markets/orders", base_url))
        .json(&json!({
            "market_id": group_id,
            "price_bps": 80,
            "quantity": 50,
            "order": create_signed_order_payload(&user_c, &argentina_no, OrderSide::Buy, 80, 50, 803, &anvil.addresses.ctf_exchange, anvil.chain_id)
        }))
        .send()
        .await
        .unwrap();
    assert_eq!(buy_arg_no.status(), StatusCode::CREATED);

    // User D places crossing BUY YES @ 20¢ for 50 shares on Argentina
    let buy_arg_yes = client
        .post(format!("{}/api/v1/prediction-markets/orders", base_url))
        .json(&json!({
            "market_id": group_id,
            "price_bps": 20,
            "quantity": 50,
            "order": create_signed_order_payload(&user_d, &argentina_yes, OrderSide::Buy, 20, 50, 804, &anvil.addresses.ctf_exchange, anvil.chain_id)
        }))
        .send()
        .await
        .unwrap();
    assert_eq!(buy_arg_yes.status(), StatusCode::CREATED);

    // 6. Verify on-chain ERC-1155 candidate outcome tokens delivered
    wait_for_erc1155_balance(
        &anvil.blockchain_client,
        &anvil.addresses.conditional_tokens,
        &user_a.address,
        &brazil_yes,
        100.0,
    )
    .await;

    wait_for_erc1155_balance(
        &anvil.blockchain_client,
        &anvil.addresses.conditional_tokens,
        &user_b.address,
        &brazil_no,
        100.0,
    )
    .await;

    wait_for_erc1155_balance(
        &anvil.blockchain_client,
        &anvil.addresses.conditional_tokens,
        &user_c.address,
        &argentina_no,
        50.0,
    )
    .await;

    // 7. Verify on-chain ERC-20 collateral deduction
    wait_for_erc20_balance(
        &anvil.blockchain_client,
        &anvil.addresses.makar_coin,
        &user_a.address,
        930.0,
    )
    .await;

    wait_for_erc20_balance(
        &anvil.blockchain_client,
        &anvil.addresses.makar_coin,
        &user_b.address,
        970.0,
    )
    .await;

    wait_for_erc20_balance(
        &anvil.blockchain_client,
        &anvil.addresses.makar_coin,
        &user_c.address,
        960.0, // 1000 - 40
    )
    .await;

    // 8. Resolve Market Group with Brazil as winner
    let resolve_res = client
        .post(format!(
            "{}/api/v1/prediction-markets/groups/{}/resolve",
            base_url, group_id
        ))
        .header("X-Operator-Key", operator_key())
        .json(&json!({ "winning_candidate_id": brazil_id }))
        .send()
        .await
        .unwrap();
    assert_eq!(resolve_res.status(), StatusCode::OK);

    // 9. User A redeems winning Brazil YES positions on-chain
    let redeem_res_a = client
        .post(format!(
            "{}/api/v1/prediction-markets/positions/redeem",
            base_url
        ))
        .json(&json!({
            "condition_id": brazil_condition,
            "user_address": user_a.address,
            "index_sets": [1, 2]
        }))
        .send()
        .await
        .unwrap();
    assert_eq!(redeem_res_a.status(), StatusCode::OK);

    // 10. User C redeems winning Argentina NO positions on-chain
    let redeem_res_c = client
        .post(format!(
            "{}/api/v1/prediction-markets/positions/redeem",
            base_url
        ))
        .json(&json!({
            "condition_id": argentina_condition,
            "user_address": user_c.address,
            "index_sets": [1, 2]
        }))
        .send()
        .await
        .unwrap();
    assert_eq!(redeem_res_c.status(), StatusCode::OK);

    // 11. Verify User A YES tokens burned and 100 MKR payout received (930 + 100 = 1030 MKR)
    wait_for_erc1155_balance(
        &anvil.blockchain_client,
        &anvil.addresses.conditional_tokens,
        &user_a.address,
        &brazil_yes,
        0.0,
    )
    .await;

    wait_for_erc20_balance(
        &anvil.blockchain_client,
        &anvil.addresses.makar_coin,
        &user_a.address,
        1030.0,
    )
    .await;

    // 12. Verify User C NO tokens burned and 50 MKR payout received (960 + 50 = 1010 MKR)
    wait_for_erc1155_balance(
        &anvil.blockchain_client,
        &anvil.addresses.conditional_tokens,
        &user_c.address,
        &argentina_no,
        0.0,
    )
    .await;

    wait_for_erc20_balance(
        &anvil.blockchain_client,
        &anvil.addresses.makar_coin,
        &user_c.address,
        1010.0,
    )
    .await;
}

#[tokio::test]
async fn test_secondary_market_direct_match_and_outcome_balance_guard() {
    let (base_url, anvil, _pool) = spawn_test_server_with_anvil().await;
    let client = Client::new();

    let user_seller = TestAccount::new_random();
    let user_minter = TestAccount::new_random();
    let user_unheld = TestAccount::new_random();
    let user_buyer = TestAccount::new_random();

    for u in [&user_seller, &user_minter, &user_buyer] {
        let _ = client
            .post(format!("{}/api/v1/prediction-markets/faucet", base_url))
            .json(&u.faucet_body(1000, &anvil))
            .send()
            .await
            .unwrap();
    }
    tokio::time::sleep(Duration::from_millis(50)).await;

    // 1. Create binary market
    let question_id = format!("0x{}", hex::encode(Uuid::new_v4().as_bytes()));
    let create_res = client
        .post(format!("{}/api/v1/prediction-markets", base_url))
        .json(&json!({
            "title": "Direct Secondary Trading Test",
            "category": "Testing",
            "description": "Market for testing secondary BUY/SELL matching",
            "oracle_address": anvil.addresses.test_oracle,
            "question_id": question_id,
            "end_date": Utc::now().to_rfc3339()
        }))
        .send()
        .await
        .unwrap();
    let market: serde_json::Value = create_res.json().await.unwrap();
    let market_id = market["id"].as_str().unwrap();
    let yes_token_id = market["yes_token_id"].as_str().unwrap().to_string();
    let no_token_id = market["no_token_id"].as_str().unwrap().to_string();

    // 2. User Seller acquires 100 YES tokens via mint match against User Minter
    let _ = client
        .post(format!("{}/api/v1/prediction-markets/orders", base_url))
        .json(&json!({
            "market_id": market_id,
            "price_bps": 60,
            "quantity": 100,
            "order": create_signed_order_payload(&user_seller, &yes_token_id, OrderSide::Buy, 60, 100, 901, &anvil.addresses.ctf_exchange, anvil.chain_id)
        }))
        .send()
        .await
        .unwrap();

    let _ = client
        .post(format!("{}/api/v1/prediction-markets/orders", base_url))
        .json(&json!({
            "market_id": market_id,
            "price_bps": 40,
            "quantity": 100,
            "order": create_signed_order_payload(&user_minter, &no_token_id, OrderSide::Buy, 40, 100, 902, &anvil.addresses.ctf_exchange, anvil.chain_id)
        }))
        .send()
        .await
        .unwrap();

    wait_for_erc1155_balance(
        &anvil.blockchain_client,
        &anvil.addresses.conditional_tokens,
        &user_seller.address,
        &yes_token_id,
        100.0,
    )
    .await;

    // 3. User Unheld (0 YES tokens) attempts to place a SELL order -> Rejected with 400
    let reject_sell = client
        .post(format!("{}/api/v1/prediction-markets/orders", base_url))
        .json(&json!({
            "market_id": market_id,
            "price_bps": 65,
            "quantity": 50,
            "order": create_signed_order_payload(&user_unheld, &yes_token_id, OrderSide::Sell, 65, 50, 903, &anvil.addresses.ctf_exchange, anvil.chain_id)
        }))
        .send()
        .await
        .unwrap();

    assert_eq!(reject_sell.status(), StatusCode::BAD_REQUEST);
    let reject_body: serde_json::Value = reject_sell.json().await.unwrap();
    assert!(reject_body["error"]
        .as_str()
        .unwrap()
        .contains("Insufficient outcome token balance"));

    // 4. User Seller places valid resting SELL order for 50 shares @ 65¢
    let sell_res = client
        .post(format!("{}/api/v1/prediction-markets/orders", base_url))
        .json(&json!({
            "market_id": market_id,
            "price_bps": 65,
            "quantity": 50,
            "order": create_signed_order_payload(&user_seller, &yes_token_id, OrderSide::Sell, 65, 50, 904, &anvil.addresses.ctf_exchange, anvil.chain_id)
        }))
        .send()
        .await
        .unwrap();

    assert_eq!(sell_res.status(), StatusCode::CREATED);
    let sell_order: serde_json::Value = sell_res.json().await.unwrap();
    let sell_order_id = sell_order["id"].as_str().unwrap();
    assert_eq!(sell_order["status"], "OPEN");

    // 5. Verify orderbook shows the resting ASK
    let depth_res = client
        .get(format!(
            "{}/api/v1/prediction-markets/{}/orderbook",
            base_url, yes_token_id
        ))
        .send()
        .await
        .unwrap();
    let depth_body: serde_json::Value = depth_res.json().await.unwrap();
    assert_eq!(depth_body["asks"].as_array().unwrap().len(), 1);
    assert_eq!(depth_body["asks"][0]["price_bps"], 65);
    assert_eq!(depth_body["asks"][0]["quantity"], 50);

    // 6. User Buyer places BUY YES for 50 shares @ 65¢ -> Direct match with resting SELL
    let buy_res = client
        .post(format!("{}/api/v1/prediction-markets/orders", base_url))
        .json(&json!({
            "market_id": market_id,
            "price_bps": 65,
            "quantity": 50,
            "order": create_signed_order_payload(&user_buyer, &yes_token_id, OrderSide::Buy, 65, 50, 905, &anvil.addresses.ctf_exchange, anvil.chain_id)
        }))
        .send()
        .await
        .unwrap();

    assert_eq!(buy_res.status(), StatusCode::CREATED);
    let buy_order: serde_json::Value = buy_res.json().await.unwrap();
    assert_eq!(buy_order["status"], "FILLED");

    // 7. Verify Seller's order transitioned to FILLED in SQLite
    let seller_orders = client
        .get(format!(
            "{}/api/v1/prediction-markets/users/{}/orders",
            base_url, user_seller.address
        ))
        .send()
        .await
        .unwrap()
        .json::<Vec<serde_json::Value>>()
        .await
        .unwrap();
    let matched_seller = seller_orders
        .iter()
        .find(|o| o["id"] == sell_order_id)
        .unwrap();
    assert_eq!(matched_seller["status"], "FILLED");
    assert_eq!(matched_seller["filled_quantity"], 50);

    // 8. Verify depth is cleared
    let depth_after = client
        .get(format!(
            "{}/api/v1/prediction-markets/{}/orderbook",
            base_url, yes_token_id
        ))
        .send()
        .await
        .unwrap()
        .json::<serde_json::Value>()
        .await
        .unwrap();
    assert_eq!(depth_after["asks"].as_array().unwrap().len(), 0);
}

#[tokio::test]
async fn test_prediction_market_user_trades_endpoint() {
    let (base_url, anvil, _pool) = spawn_test_server_with_anvil().await;
    let client = Client::new();

    let user1 = TestAccount::new_random();
    let user2 = TestAccount::new_random();

    for u in [&user1, &user2] {
        let _ = client
            .post(format!("{}/api/v1/prediction-markets/faucet", base_url))
            .json(&u.faucet_body(1000, &anvil))
            .send()
            .await
            .unwrap();
    }
    tokio::time::sleep(Duration::from_millis(50)).await;

    // Create market and execute a match
    let question_id = format!("0x{}", hex::encode(Uuid::new_v4().as_bytes()));
    let create_res = client
        .post(format!("{}/api/v1/prediction-markets", base_url))
        .json(&json!({
            "title": "Trades Endpoint Test Market",
            "category": "Testing",
            "description": "Market for testing user trades query",
            "oracle_address": anvil.addresses.test_oracle,
            "question_id": question_id,
            "end_date": Utc::now().to_rfc3339()
        }))
        .send()
        .await
        .unwrap();
    if create_res.status() != StatusCode::CREATED {
        let status = create_res.status();
        let text = create_res.text().await.unwrap();
        panic!("Create market failed with status {}: {}", status, text);
    }
    let market: serde_json::Value = create_res.json().await.unwrap();
    let market_id = market["id"].as_str().unwrap();
    let yes_token_id = market["yes_token_id"].as_str().unwrap();
    let no_token_id = market["no_token_id"].as_str().unwrap();

    let _ = client
        .post(format!("{}/api/v1/prediction-markets/orders", base_url))
        .json(&json!({
            "market_id": market_id,
            "price_bps": 55,
            "quantity": 80,
            "order": create_signed_order_payload(&user1, yes_token_id, OrderSide::Buy, 55, 80, 1001, &anvil.addresses.ctf_exchange, anvil.chain_id)
        }))
        .send()
        .await
        .unwrap();

    let _ = client
        .post(format!("{}/api/v1/prediction-markets/orders", base_url))
        .json(&json!({
            "market_id": market_id,
            "price_bps": 45,
            "quantity": 80,
            "order": create_signed_order_payload(&user2, no_token_id, OrderSide::Buy, 45, 80, 1002, &anvil.addresses.ctf_exchange, anvil.chain_id)
        }))
        .send()
        .await
        .unwrap();

    // Allow settlement worker to persist trades (poll for async persistence)
    let mut trades1: Vec<serde_json::Value> = Vec::new();
    for _ in 0..50 {
        tokio::time::sleep(Duration::from_millis(50)).await;
        let trades_res1 = client
            .get(format!(
                "{}/api/v1/prediction-markets/users/{}/trades",
                base_url, user1.address
            ))
            .send()
            .await
            .unwrap();
        if trades_res1.status() == StatusCode::OK {
            let list: Vec<serde_json::Value> = trades_res1.json().await.unwrap();
            if !list.is_empty() {
                trades1 = list;
                break;
            }
        }
    }

    assert_eq!(trades1.len(), 1, "User 1 should have 1 settled trade");
    assert_eq!(trades1[0]["buyer"], user1.address);
    assert_eq!(trades1[0]["token_id"], yes_token_id);
    assert_eq!(trades1[0]["price_bps"], 55);
    assert_eq!(trades1[0]["quantity"], 80);
    assert_eq!(trades1[0]["collateral_amount"], 44);
    assert!(trades1[0]["tx_hash"].as_str().unwrap().starts_with("0x"));

    // 2. Query trades for user2
    let trades_res2 = client
        .get(format!(
            "{}/api/v1/prediction-markets/users/{}/trades",
            base_url, user2.address
        ))
        .send()
        .await
        .unwrap();
    assert_eq!(trades_res2.status(), StatusCode::OK);
    let trades2: Vec<serde_json::Value> = trades_res2.json().await.unwrap();
    assert_eq!(trades2.len(), 1);
    assert_eq!(trades2[0]["buyer"], user2.address);
    assert_eq!(trades2[0]["token_id"], no_token_id);
    assert_eq!(trades2[0]["price_bps"], 45);
    assert_eq!(trades2[0]["quantity"], 80);
    assert_eq!(trades2[0]["collateral_amount"], 36);

    // 3. Query trades for uninvolved user -> empty list
    let uninvolved = random_eth_address();
    let empty_trades = client
        .get(format!(
            "{}/api/v1/prediction-markets/users/{}/trades",
            base_url, uninvolved
        ))
        .send()
        .await
        .unwrap()
        .json::<Vec<serde_json::Value>>()
        .await
        .unwrap();
    assert!(empty_trades.is_empty());
}

#[tokio::test]
async fn test_prediction_market_input_validations_and_limits() {
    let (base_url, anvil, _pool) = spawn_test_server_with_anvil().await;
    let client = Client::new();

    let user = TestAccount::new_random();

    // 1. Order price < 1¢ -> 400 Bad Request
    let res_low_price = client
        .post(format!("{}/api/v1/prediction-markets/orders", base_url))
        .json(&json!({
            "market_id": Uuid::new_v4().to_string(),
            "price_bps": 0,
            "quantity": 10,
            "order": create_signed_order_payload(&user, "0x123", OrderSide::Buy, 0, 10, 1, &anvil.addresses.ctf_exchange, anvil.chain_id)
        }))
        .send()
        .await
        .unwrap();
    assert_eq!(res_low_price.status(), StatusCode::BAD_REQUEST);

    // 2. Order price > 99¢ -> 400 Bad Request
    let res_high_price = client
        .post(format!("{}/api/v1/prediction-markets/orders", base_url))
        .json(&json!({
            "market_id": Uuid::new_v4().to_string(),
            "price_bps": 100,
            "quantity": 10,
            "order": create_signed_order_payload(&user, "0x123", OrderSide::Buy, 100, 10, 2, &anvil.addresses.ctf_exchange, anvil.chain_id)
        }))
        .send()
        .await
        .unwrap();
    assert_eq!(res_high_price.status(), StatusCode::BAD_REQUEST);

    // 3. Order quantity <= 0 -> 400 Bad Request
    let res_zero_qty = client
        .post(format!("{}/api/v1/prediction-markets/orders", base_url))
        .json(&json!({
            "market_id": Uuid::new_v4().to_string(),
            "price_bps": 50,
            "quantity": 0,
            "order": create_signed_order_payload(&user, "0x123", OrderSide::Buy, 50, 0, 3, &anvil.addresses.ctf_exchange, anvil.chain_id)
        }))
        .send()
        .await
        .unwrap();
    assert_eq!(res_zero_qty.status(), StatusCode::BAD_REQUEST);

    // 4. Faucet amount 0 -> 400 Bad Request
    let res_faucet_zero = client
        .post(format!("{}/api/v1/prediction-markets/faucet", base_url))
        .json(&json!({ "recipient": user.address, "amount": 0 }))
        .send()
        .await
        .unwrap();
    assert_eq!(res_faucet_zero.status(), StatusCode::BAD_REQUEST);

    // 5. Faucet amount > 100,000 -> 400 Bad Request
    let res_faucet_high = client
        .post(format!("{}/api/v1/prediction-markets/faucet", base_url))
        .json(&json!({ "recipient": user.address, "amount": 200_000 }))
        .send()
        .await
        .unwrap();
    assert_eq!(res_faucet_high.status(), StatusCode::BAD_REQUEST);

    // 6. Market Group with empty title -> 400 Bad Request
    let res_group_empty_title = client
        .post(format!("{}/api/v1/prediction-markets/groups", base_url))
        .json(&json!({
            "title": "   ",
            "category": "General",
            "description": "Empty title test",
            "candidates": [{ "name": "A" }, { "name": "B" }]
        }))
        .send()
        .await
        .unwrap();
    assert_eq!(res_group_empty_title.status(), StatusCode::BAD_REQUEST);

    // 7. Market Group with empty candidate name -> 400 Bad Request
    let res_group_empty_candidate = client
        .post(format!("{}/api/v1/prediction-markets/groups", base_url))
        .json(&json!({
            "title": "Valid Title",
            "category": "General",
            "description": "Empty candidate name test",
            "candidates": [{ "name": "A" }, { "name": "  " }]
        }))
        .send()
        .await
        .unwrap();
    assert_eq!(res_group_empty_candidate.status(), StatusCode::BAD_REQUEST);
}

#[tokio::test]
async fn test_anvil_harness_is_isolated() {
    use testkit::AnvilTestServer;

    let tracked = |rel: &str| {
        std::fs::read(
            std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
                .join("..")
                .join(rel),
        )
        .unwrap()
    };
    let contracts_before = tracked("contracts/addresses.json");
    let frontend_before = tracked("frontend/src/contracts/addresses.json");

    let (a, b) = tokio::join!(AnvilTestServer::start(), AnvilTestServer::start());
    let (a, b) = (a.expect("first chain"), b.expect("second chain"));

    assert_ne!(a.rpc_url, b.rpc_url, "chains must not share an RPC node");
    for chain in [&a, &b] {
        assert!(!chain.addresses.ctf_exchange.is_empty());
        let code = rpc_call(
            &chain.rpc_url,
            "eth_getCode",
            json!([chain.addresses.ctf_exchange, "latest"]),
        )
        .await;
        let code = code.as_str().unwrap_or("0x");
        assert!(
            code.len() > 2,
            "ctf_exchange has no code on {}",
            chain.rpc_url
        );
    }

    assert_eq!(contracts_before, tracked("contracts/addresses.json"));
    assert_eq!(
        frontend_before,
        tracked("frontend/src/contracts/addresses.json")
    );
}

async fn rpc_call(url: &str, method: &str, params: serde_json::Value) -> serde_json::Value {
    let res: serde_json::Value = Client::new()
        .post(url)
        .json(&json!({"jsonrpc": "2.0", "method": method, "params": params, "id": 1}))
        .send()
        .await
        .unwrap()
        .json()
        .await
        .unwrap();
    res["result"].clone()
}

#[tokio::test]
async fn test_resolve_requires_operator_key() {
    let (base_url, anvil, _pool) = spawn_test_server_with_anvil().await;
    let client = Client::new();

    // A binary market and a market group, both open.
    let create_res = client
        .post(format!("{}/api/v1/prediction-markets", base_url))
        .json(&json!({
            "title": "Operator-only resolution",
            "category": "Crypto",
            "description": "Only the operator may resolve.",
            "oracle_address": anvil.addresses.test_oracle,
            "question_id": format!("0x{}", hex::encode(Uuid::new_v4().as_bytes())),
            "end_date": Utc::now().to_rfc3339()
        }))
        .send()
        .await
        .unwrap();
    let create_status = create_res.status();
    let market: serde_json::Value = create_res.json().await.unwrap();
    assert_eq!(
        create_status,
        StatusCode::CREATED,
        "create market: {market}"
    );
    let market_id = market["id"].as_str().unwrap().to_string();

    let group_res = client
        .post(format!("{}/api/v1/prediction-markets/groups", base_url))
        .json(&json!({
            "title": "Operator-only group",
            "category": "Politics",
            "description": "Only the operator may resolve.",
            "candidates": [{ "name": "A" }, { "name": "B" }]
        }))
        .send()
        .await
        .unwrap();
    let group_status = group_res.status();
    let group: serde_json::Value = group_res.json().await.unwrap();
    assert_eq!(group_status, StatusCode::CREATED, "create group: {group}");
    let group_id = group["id"].as_str().unwrap().to_string();
    let winner_id = group["candidates"][0]["id"].as_str().unwrap().to_string();

    let market_url = format!(
        "{}/api/v1/prediction-markets/{}/resolve",
        base_url, market_id
    );
    let group_url = format!(
        "{}/api/v1/prediction-markets/groups/{}/resolve",
        base_url, group_id
    );
    let market_body = json!({ "outcome": "YES" });
    let group_body = json!({ "winning_candidate_id": winner_id });

    // No header, then a wrong key: 401 with the API's error body, on both endpoints.
    for (url, body) in [(&market_url, &market_body), (&group_url, &group_body)] {
        let res = client.post(url).json(body).send().await.unwrap();
        assert_eq!(res.status(), StatusCode::UNAUTHORIZED);
        let err: serde_json::Value = res.json().await.unwrap();
        assert_eq!(err["status"], 401);
        assert_eq!(err["code"], "UNAUTHORIZED");

        let res = client
            .post(url)
            .header("X-Operator-Key", "not-the-operator-key")
            .json(body)
            .send()
            .await
            .unwrap();
        assert_eq!(res.status(), StatusCode::UNAUTHORIZED);
    }

    // Nothing was resolved.
    let read_market_status = || async {
        let m: serde_json::Value = client
            .get(format!(
                "{}/api/v1/prediction-markets/{}",
                base_url, market_id
            ))
            .send()
            .await
            .unwrap()
            .json()
            .await
            .unwrap();
        m["status"].as_str().unwrap().to_string()
    };
    assert_eq!(read_market_status().await, "OPEN");
    let groups: Vec<serde_json::Value> = client
        .get(format!("{}/api/v1/prediction-markets/groups", base_url))
        .send()
        .await
        .unwrap()
        .json()
        .await
        .unwrap();
    let g = groups.iter().find(|g| g["id"] == group["id"]).unwrap();
    assert_eq!(g["status"], "OPEN");

    // The right key resolves the market.
    let res = client
        .post(&market_url)
        .header("X-Operator-Key", operator_key())
        .json(&market_body)
        .send()
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::OK);
    assert_eq!(read_market_status().await, "RESOLVED");
}

#[tokio::test]
async fn test_contract_addresses_endpoint() {
    let (base_url, anvil, _pool) = spawn_test_server_with_anvil().await;

    let res = Client::new()
        .get(format!("{}/api/v1/prediction-markets/addresses", base_url))
        .send()
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::OK);
    let body: serde_json::Value = res.json().await.unwrap();
    assert_eq!(body["ctfExchange"], anvil.addresses.ctf_exchange);
    assert_eq!(body["testOracle"], anvil.addresses.test_oracle);
}

/// Status of `order_id` as listed for `maker`, and the number of bid levels resting on `token_id`.
async fn order_state(
    client: &Client,
    base_url: &str,
    maker: &str,
    order_id: &str,
    token_id: &str,
) -> (String, usize) {
    let orders: Vec<serde_json::Value> = client
        .get(format!(
            "{}/api/v1/prediction-markets/users/{}/orders",
            base_url, maker
        ))
        .send()
        .await
        .unwrap()
        .json()
        .await
        .unwrap();
    let status = orders
        .iter()
        .find(|o| o["id"] == order_id)
        .map(|o| o["status"].as_str().unwrap().to_string())
        .expect("order is listed for its maker");
    let book: serde_json::Value = client
        .get(format!(
            "{}/api/v1/prediction-markets/{}/orderbook",
            base_url, token_id
        ))
        .send()
        .await
        .unwrap()
        .json()
        .await
        .unwrap();
    (status, book["bids"].as_array().unwrap().len())
}

#[tokio::test]
async fn test_cancel_and_faucet_require_owner_signature() {
    let (base_url, anvil, _pool) = spawn_test_server_with_anvil().await;
    let client = Client::new();

    let owner = TestAccount::new_random();
    let stranger = TestAccount::new_random();

    // Fund the owner (signed by its own key) and place a resting order.
    let res = client
        .post(format!("{}/api/v1/prediction-markets/faucet", base_url))
        .json(&owner.faucet_body(1000, &anvil))
        .send()
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::OK);
    wait_for_erc20_balance(
        &anvil.blockchain_client,
        &anvil.addresses.makar_coin,
        &owner.address,
        1000.0,
    )
    .await;

    let question_id = format!("0x{}", hex::encode(Uuid::new_v4().as_bytes()));
    let market: serde_json::Value = client
        .post(format!("{}/api/v1/prediction-markets", base_url))
        .json(&json!({
            "title": "Signed cancel market",
            "category": "Testing",
            "description": "Cancelling needs the order signer's signature",
            "oracle_address": anvil.addresses.test_oracle,
            "question_id": question_id,
            "end_date": Utc::now().to_rfc3339()
        }))
        .send()
        .await
        .unwrap()
        .json()
        .await
        .unwrap();
    let market_id = market["id"].as_str().unwrap();
    let yes_token_id = market["yes_token_id"].as_str().unwrap();

    let res = client
        .post(format!("{}/api/v1/prediction-markets/orders", base_url))
        .json(&json!({
            "market_id": market_id,
            "price_bps": 40,
            "quantity": 100,
            "order": create_signed_order_payload(&owner, yes_token_id, OrderSide::Buy, 40, 100, 777, &anvil.addresses.ctf_exchange, anvil.chain_id)
        }))
        .send()
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::CREATED);
    let order: serde_json::Value = res.json().await.unwrap();
    let order_id = order["id"].as_str().unwrap().to_string();
    assert_eq!(
        order_state(&client, &base_url, &owner.address, &order_id, yes_token_id).await,
        ("OPEN".to_string(), 1)
    );

    let cancel_url = format!(
        "{}/api/v1/prediction-markets/orders/{}/cancel",
        base_url, order_id
    );
    let now = Utc::now().timestamp() as u64;
    let rejected_cancels = [
        ("no body", None),
        ("no signature", Some(json!({ "deadline": auth_deadline() }))),
        ("another key", Some(stranger.cancel_body(&order_id, &anvil))),
        (
            "expired deadline",
            Some(owner.cancel_body_with_deadline(&order_id, now - 1, &anvil)),
        ),
        (
            "deadline over 10 minutes ahead",
            Some(owner.cancel_body_with_deadline(&order_id, now + 3600, &anvil)),
        ),
        (
            "signature for another order id",
            Some(owner.cancel_body(&Uuid::new_v4().to_string(), &anvil)),
        ),
    ];
    for (what, body) in rejected_cancels {
        let mut req = client.post(&cancel_url);
        if let Some(body) = body {
            req = req.json(&body);
        }
        let res = req.send().await.unwrap();
        assert_eq!(
            res.status(),
            StatusCode::UNAUTHORIZED,
            "cancel with {}",
            what
        );
        assert_eq!(
            order_state(&client, &base_url, &owner.address, &order_id, yes_token_id).await,
            ("OPEN".to_string(), 1),
            "order must stay open after cancel with {}",
            what
        );
    }

    let res = client
        .post(&cancel_url)
        .json(&owner.cancel_body(&order_id, &anvil))
        .send()
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::OK);
    assert_eq!(
        order_state(&client, &base_url, &owner.address, &order_id, yes_token_id).await,
        ("CANCELLED".to_string(), 0)
    );

    // Faucet: only the recipient's own signature mints.
    let recipient = TestAccount::new_random();
    let faucet_url = format!("{}/api/v1/prediction-markets/faucet", base_url);
    let balance = || async {
        anvil
            .blockchain_client
            .get_erc20_balance(&anvil.addresses.makar_coin, &recipient.address)
            .await
    };

    let unsigned = json!({ "recipient": recipient.address, "amount": 1000 });
    let mut by_stranger = recipient.faucet_body(1000, &anvil);
    let stranger_sig = sign_faucet_request(
        &recipient.address,
        1000,
        by_stranger["deadline"].as_u64().unwrap(),
        &anvil.addresses.ctf_exchange,
        anvil.chain_id,
        &stranger.signing_key,
    )
    .unwrap();
    by_stranger["signature"] = json!(stranger_sig);
    let mut amount_changed = recipient.faucet_body(1000, &anvil);
    amount_changed["amount"] = json!(100_000);

    for (what, body) in [
        ("no signature", unsigned),
        ("another key", by_stranger),
        ("a signature over another amount", amount_changed),
    ] {
        let res = client.post(&faucet_url).json(&body).send().await.unwrap();
        assert_eq!(
            res.status(),
            StatusCode::UNAUTHORIZED,
            "faucet with {}",
            what
        );
        tokio::time::sleep(Duration::from_millis(50)).await;
        assert_eq!(
            balance().await,
            0.0,
            "nothing minted for faucet with {}",
            what
        );
    }

    let res = client
        .post(&faucet_url)
        .json(&recipient.faucet_body(1000, &anvil))
        .send()
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::OK);
    wait_for_erc20_balance(
        &anvil.blockchain_client,
        &anvil.addresses.makar_coin,
        &recipient.address,
        1000.0,
    )
    .await;

    let res = client
        .post(&faucet_url)
        .json(&recipient.faucet_body(1000, &anvil))
        .send()
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::TOO_MANY_REQUESTS);
    tokio::time::sleep(Duration::from_millis(50)).await;
    assert_eq!(
        balance().await,
        1000.0,
        "second mint within 60 s must not mint"
    );

    // The frontend mints to the SimpleAccount its wallet key owns: the owner's signature counts
    // for that account, and a stranger's does not.
    let deploy: serde_json::Value = client
        .post(format!(
            "{}/api/v1/prediction-markets/account/deploy",
            base_url
        ))
        .json(&json!({ "owner": recipient.address }))
        .send()
        .await
        .unwrap()
        .json()
        .await
        .unwrap();
    let smart_account = deploy["account"].as_str().unwrap().to_string();
    let deadline = auth_deadline();
    let sign_for_account = |key: &SigningKey| {
        sign_faucet_request(
            &smart_account,
            500,
            deadline,
            &anvil.addresses.ctf_exchange,
            anvil.chain_id,
            key,
        )
        .unwrap()
    };
    for (key, expected) in [
        (&stranger.signing_key, StatusCode::UNAUTHORIZED),
        (&recipient.signing_key, StatusCode::OK),
    ] {
        let res = client
            .post(&faucet_url)
            .json(&json!({
                "recipient": smart_account,
                "amount": 500,
                "deadline": deadline,
                "signature": sign_for_account(key),
            }))
            .send()
            .await
            .unwrap();
        assert_eq!(res.status(), expected);
    }
}

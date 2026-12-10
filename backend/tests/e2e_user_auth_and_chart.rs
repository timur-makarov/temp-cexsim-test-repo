pub mod testkit;

use axum::http::StatusCode;
use chrono::Utc;
use market::domains::market::dto::CandlePoint;
use market::domains::order::model::OrderSide;
use testkit::TestApp;

#[tokio::test]
async fn test_user_registration_and_authentication() {
    let app = TestApp::spawn().await;

    // 1. Create a new user
    let user = app.create_user_success("alice_trader").await;
    assert_eq!(user.username, "alice_trader");

    // 2. Duplicate username returns 409 Conflict
    let (status_conflict, _) = app.create_user("alice_trader").await;
    assert_eq!(status_conflict, StatusCode::CONFLICT);

    // 3. GET /api/v1/users/me with valid Bearer token returns profile
    let (me_status, me_resp) = app.get_me(Some(&user.id)).await;
    assert_eq!(me_status, StatusCode::OK);
    let me_body: market::domains::user::dto::UserResponse = me_resp.json().await.unwrap();
    assert_eq!(me_body.id, user.id);
    assert_eq!(me_body.username, "alice_trader");

    // 4. GET /api/v1/users/me without token returns 401 Unauthorized
    let (no_auth_status, _) = app.get_me(None).await;
    assert_eq!(no_auth_status, StatusCode::UNAUTHORIZED);

    // 5. GET /api/v1/users/me with invalid token returns 401 Unauthorized
    let (invalid_auth_status, _) = app.get_me(Some("invalid_fake_user_id_12345")).await;
    assert_eq!(invalid_auth_status, StatusCode::UNAUTHORIZED);
}

#[tokio::test]
async fn test_bot_stateless_identification_and_order_placement() {
    let app = TestApp::spawn().await;

    // Bot places limit order without registering as a user in the database
    let (status, bot_order) = app
        .place_limit_order_as("bot:mm_maker_alpha", "BTC-USD", OrderSide::Buy, 50000, 10)
        .await;
    assert_eq!(status, StatusCode::CREATED);
    assert_eq!(bot_order.order.user_id, "bot:mm_maker_alpha");

    // Bot can query its own order
    let (view_status, _) = app
        .get_order_as("bot:mm_maker_alpha", &bot_order.order.id)
        .await;
    assert_eq!(view_status, StatusCode::OK);
}

#[tokio::test]
async fn test_order_authorization_and_ownership_guards() {
    let app = TestApp::spawn().await;

    let alice = app.create_user_success("alice").await;
    let bob = app.create_user_success("bob").await;

    // 1. Placing order without Authorization header returns 401 Unauthorized
    let unauth_resp = app
        .client
        .post(format!("{}/api/v1/orders", app.base_url))
        .json(&serde_json::json!({
            "symbol": "BTC-USD",
            "side": "BUY",
            "order_type": "LIMIT",
            "price": 50000,
            "quantity": 10
        }))
        .send()
        .await
        .unwrap();
    assert_eq!(unauth_resp.status(), StatusCode::UNAUTHORIZED);

    // 2. Alice places an order
    let (status, alice_order) = app
        .place_limit_order_as(&alice.id, "BTC-USD", OrderSide::Buy, 50000, 10)
        .await;
    assert_eq!(status, StatusCode::CREATED);
    assert_eq!(alice_order.order.user_id, alice.id);

    let order_id = &alice_order.order.id;

    // 3. Alice can retrieve her own order
    let (alice_view_status, _) = app.get_order_as(&alice.id, order_id).await;
    assert_eq!(alice_view_status, StatusCode::OK);

    // 4. Bob cannot retrieve Alice's order -> 403 Forbidden
    let (bob_view_status, _) = app.get_order_as(&bob.id, order_id).await;
    assert_eq!(bob_view_status, StatusCode::FORBIDDEN);

    // 5. Bob cannot cancel Alice's order -> 403 Forbidden
    let (bob_cancel_status, _) = app.cancel_order_as(&bob.id, order_id).await;
    assert_eq!(bob_cancel_status, StatusCode::FORBIDDEN);

    // 6. Alice cancels her own order -> 200 OK
    let (alice_cancel_status, _) = app.cancel_order_as(&alice.id, order_id).await;
    assert_eq!(alice_cancel_status, StatusCode::OK);
}

#[tokio::test]
async fn test_trades_buyer_seller_attribution() {
    let app = TestApp::spawn().await;

    let seller = app.create_user_success("seller_sam").await;
    let buyer = app.create_user_success("buyer_ben").await;

    // Seller places Sell 5 @ 10000
    let (_, sell_resp) = app
        .place_limit_order_as(&seller.id, "BTC-USD", OrderSide::Sell, 10000, 5)
        .await;

    // Buyer places Buy 5 @ 10000 -> executes trade
    let (_, buy_resp) = app
        .place_limit_order_as(&buyer.id, "BTC-USD", OrderSide::Buy, 10000, 5)
        .await;

    assert_eq!(buy_resp.trades.len(), 1);
    let trade = &buy_resp.trades[0];
    assert_eq!(trade.buyer_user_id, buyer.id);
    assert_eq!(trade.seller_user_id, seller.id);
    assert_eq!(trade.buy_order_id, buy_resp.order.id);
    assert_eq!(trade.sell_order_id, sell_resp.order.id);
}

#[tokio::test]
async fn test_candlestick_chart_aggregation_endpoint() {
    let app = TestApp::spawn().await;
    let symbol = "BTC-USD";

    let maker = app.create_user_success("chart_maker").await;
    let taker = app.create_user_success("chart_taker").await;

    let start_sec = Utc::now().timestamp() - 2;

    // Execute 4 consecutive trades at specific prices (182.50, 185.00, 181.20, 184.10)
    // 1. Trade 1: Open @ 18250 (qty 10)
    app.place_limit_order_as(&maker.id, symbol, OrderSide::Sell, 18250, 10)
        .await;
    app.place_limit_order_as(&taker.id, symbol, OrderSide::Buy, 18250, 10)
        .await;

    // 2. Trade 2: High @ 18500 (qty 20)
    app.place_limit_order_as(&maker.id, symbol, OrderSide::Sell, 18500, 20)
        .await;
    app.place_limit_order_as(&taker.id, symbol, OrderSide::Buy, 18500, 20)
        .await;

    // 3. Trade 3: Low @ 18120 (qty 15)
    app.place_limit_order_as(&maker.id, symbol, OrderSide::Buy, 18120, 15)
        .await;
    app.place_limit_order_as(&taker.id, symbol, OrderSide::Sell, 18120, 15)
        .await;

    // 4. Trade 4: Close @ 18410 (qty 30)
    app.place_limit_order_as(&maker.id, symbol, OrderSide::Sell, 18410, 30)
        .await;
    app.place_limit_order_as(&taker.id, symbol, OrderSide::Buy, 18410, 30)
        .await;

    let end_sec = Utc::now().timestamp() + 5;

    // 1. Query chart endpoint with 1m interval
    let (status, resp) = app.get_chart(symbol, start_sec, end_sec, Some("1m")).await;
    assert_eq!(status, StatusCode::OK);

    let candles: Vec<CandlePoint> = resp.json().await.unwrap();
    assert_eq!(candles.len(), 1);

    let candle = &candles[0];
    assert_eq!(candle.open, 182.50);
    assert_eq!(candle.high, 185.00);
    assert_eq!(candle.low, 181.20);
    assert_eq!(candle.close, 184.10);
    assert_eq!(candle.volume, 10 + 20 + 15 + 30); // 75 units

    // 2. Query chart endpoint with 5s, 1h, 1d resolutions
    for tf in ["1s", "5s", "5m", "15m", "1h", "1d"] {
        let (tf_status, tf_resp) = app.get_chart(symbol, start_sec, end_sec, Some(tf)).await;
        assert_eq!(tf_status, StatusCode::OK);
        let tf_candles: Vec<CandlePoint> = tf_resp.json().await.unwrap();
        assert!(!tf_candles.is_empty());
        let total_vol: i64 = tf_candles.iter().map(|c| c.volume).sum();
        assert_eq!(total_vol, 75);
    }

    // 3. Query custom resolution (e.g. 10s fallback from 1s)
    let (custom_status, custom_resp) = app.get_chart(symbol, start_sec, end_sec, Some("10s")).await;
    assert_eq!(custom_status, StatusCode::OK);
    let custom_candles: Vec<CandlePoint> = custom_resp.json().await.unwrap();
    assert!(!custom_candles.is_empty());
    let custom_vol: i64 = custom_candles.iter().map(|c| c.volume).sum();
    assert_eq!(custom_vol, 75);

    // 4. Test invalid timestamp range (start_ts > end_ts) returns 400 Bad Request
    let (bad_status, _) = app.get_chart(symbol, end_sec, start_sec, None).await;
    assert_eq!(bad_status, StatusCode::BAD_REQUEST);
}

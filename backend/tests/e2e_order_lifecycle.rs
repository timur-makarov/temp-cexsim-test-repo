pub mod testkit;

use axum::http::StatusCode;
use market::domains::order::model::{OrderSide, OrderStatus};
use serde_json::json;
use testkit::TestApp;

#[tokio::test]
async fn test_order_cancellation_lifecycle() {
    let app = TestApp::spawn().await;

    // Place an open order
    let (_, place_resp) = app
        .place_limit_order("BTC-USD", OrderSide::Buy, 45000, 5)
        .await;
    let order_id = place_resp.order.id;

    // 1. Successful cancellation
    let cancel_resp = app.cancel_order_success(&order_id).await;
    assert_eq!(cancel_resp.order.status, OrderStatus::Cancelled);

    // 2. Double cancellation returns 409 Conflict
    let (status_2, _) = app.cancel_order(&order_id).await;
    assert_eq!(status_2, StatusCode::CONFLICT);

    // 3. Cancelling non-existent order returns 404
    let (status_404, _) = app.cancel_order("non-existent-uuid").await;
    assert_eq!(status_404, StatusCode::NOT_FOUND);

    // 4. Cancelling filled order returns 409 Conflict
    let (_, sell_resp) = app
        .place_limit_order("BTC-USD", OrderSide::Sell, 50000, 1)
        .await;
    let (_, buy_resp) = app
        .place_limit_order("BTC-USD", OrderSide::Buy, 50000, 1)
        .await;
    assert_eq!(buy_resp.order.status, OrderStatus::Filled);

    let (status_conflict, _) = app.cancel_order(&sell_resp.order.id).await;
    assert_eq!(status_conflict, StatusCode::CONFLICT);
}

#[tokio::test]
async fn test_orderbook_depth_and_trade_history() {
    let app = TestApp::spawn().await;
    let symbol = "BTC-USD";

    // Place resting bids
    app.place_limit_order(symbol, OrderSide::Buy, 3000, 10)
        .await;
    app.place_limit_order(symbol, OrderSide::Buy, 3000, 15)
        .await; // same price level -> aggregate
    app.place_limit_order(symbol, OrderSide::Buy, 2990, 5).await;

    // Place resting asks
    app.place_limit_order(symbol, OrderSide::Sell, 3100, 20)
        .await;
    app.place_limit_order(symbol, OrderSide::Sell, 3150, 8)
        .await;

    // Verify Order Book Depth
    let (depth_status, depth) = app.get_orderbook(symbol).await;
    assert_eq!(depth_status, StatusCode::OK);
    assert_eq!(depth.symbol, symbol);

    // Bids should have 2 levels: 3000 (qty 25, count 2) and 2990 (qty 5, count 1)
    assert_eq!(depth.bids.len(), 2);
    assert_eq!(depth.bids[0].price, 3000);
    assert_eq!(depth.bids[0].quantity, 25);
    assert_eq!(depth.bids[0].order_count, 2);
    assert_eq!(depth.bids[1].price, 2990);
    assert_eq!(depth.bids[1].quantity, 5);

    // Asks should have 2 levels: 3100 (qty 20, count 1) and 3150 (qty 8, count 1)
    assert_eq!(depth.asks.len(), 2);
    assert_eq!(depth.asks[0].price, 3100);
    assert_eq!(depth.asks[0].quantity, 20);
    assert_eq!(depth.asks[1].price, 3150);
    assert_eq!(depth.asks[1].quantity, 8);

    // Execute a trade by crossing spread
    let (_, trade_match) = app.place_limit_order(symbol, OrderSide::Buy, 3100, 5).await;
    assert_eq!(trade_match.trades.len(), 1);

    // Query Trade History
    let (trades_status, trade_history) = app.get_trades(symbol).await;
    assert_eq!(trades_status, StatusCode::OK);
    assert_eq!(trade_history.symbol, symbol);
    assert_eq!(trade_history.trades.len(), 1);
    assert_eq!(trade_history.trades[0].price, 3100);
    assert_eq!(trade_history.trades[0].quantity, 5);
}

#[tokio::test]
async fn test_input_validation_boundary_rejections() {
    let app = TestApp::spawn().await;

    // 1. Negative / zero price
    let invalid_price = json!({
        "symbol": "BTC-USD",
        "side": "BUY",
        "order_type": "LIMIT",
        "price": -100,
        "quantity": 10
    });
    let resp = app.place_order_raw(&invalid_price).await;
    assert_eq!(resp.status(), StatusCode::BAD_REQUEST);

    // 2. Zero quantity
    let zero_qty = json!({
        "symbol": "BTC-USD",
        "side": "BUY",
        "order_type": "LIMIT",
        "price": 50000,
        "quantity": 0
    });
    let resp = app.place_order_raw(&zero_qty).await;
    assert_eq!(resp.status(), StatusCode::BAD_REQUEST);

    // 3. Empty symbol
    let empty_symbol = json!({
        "symbol": "   ",
        "side": "BUY",
        "order_type": "LIMIT",
        "price": 50000,
        "quantity": 5
    });
    let resp = app.place_order_raw(&empty_symbol).await;
    assert_eq!(resp.status(), StatusCode::BAD_REQUEST);
}

#[tokio::test]
async fn test_cex_style_0_01_pct_tick_depth_aggregation() {
    let app = TestApp::spawn().await;
    let symbol = "BTC-USD";
    let mid_price = 5000000; // $50,000.00

    let tick_size =
        market::domains::order::dto::PlaceOrderRequest::calculate_tick_size_0_01_pct(mid_price);
    assert_eq!(tick_size, 500); // 0.01% of 5,000,000 is 500 cents ($5.00)

    // User A and User B place bids on exact 0.01% tick levels
    let user_a = app.create_user_success("maker_a").await;
    let user_b = app.create_user_success("maker_b").await;

    // Bid 1 (-1 tick = $49,995.00)
    let bid_level_1 = mid_price - tick_size;
    app.place_limit_order_as(&user_a.id, symbol, OrderSide::Buy, bid_level_1, 10)
        .await;
    app.place_limit_order_as(&user_b.id, symbol, OrderSide::Buy, bid_level_1, 20)
        .await;

    // Bid 2 (-2 ticks = $49,990.00)
    let bid_level_2 = mid_price - (2 * tick_size);
    app.place_limit_order_as(&user_a.id, symbol, OrderSide::Buy, bid_level_2, 15)
        .await;

    // Ask 1 (+1 tick = $50,005.00)
    let ask_level_1 = mid_price + tick_size;
    app.place_limit_order_as(&user_a.id, symbol, OrderSide::Sell, ask_level_1, 12)
        .await;
    app.place_limit_order_as(&user_b.id, symbol, OrderSide::Sell, ask_level_1, 18)
        .await;

    // Ask 2 (+2 ticks = $50,010.00)
    let ask_level_2 = mid_price + (2 * tick_size);
    app.place_limit_order_as(&user_b.id, symbol, OrderSide::Sell, ask_level_2, 25)
        .await;

    // Verify L2 Depth shows CEX discrete tick ladder
    let (status, depth) = app.get_orderbook(symbol).await;
    assert_eq!(status, StatusCode::OK);
    assert_eq!(depth.bids.len(), 2);
    assert_eq!(depth.bids[0].price, 4999500);
    assert_eq!(depth.bids[0].quantity, 30); // 10 + 20 aggregated
    assert_eq!(depth.bids[0].order_count, 2);

    assert_eq!(depth.bids[1].price, 4999000);
    assert_eq!(depth.bids[1].quantity, 15);
    assert_eq!(depth.bids[1].order_count, 1);

    assert_eq!(depth.asks.len(), 2);
    assert_eq!(depth.asks[0].price, 5000500);
    assert_eq!(depth.asks[0].quantity, 30); // 12 + 18 aggregated
    assert_eq!(depth.asks[0].order_count, 2);

    assert_eq!(depth.asks[1].price, 5001000);
    assert_eq!(depth.asks[1].quantity, 25);
    assert_eq!(depth.asks[1].order_count, 1);
}

#[tokio::test]
async fn test_order_size_upper_bounds() {
    let app = TestApp::spawn().await;
    let order = |order_type: &str, price: i64, quantity: i64| {
        json!({
            "symbol": "BTC-USD",
            "side": "BUY",
            "order_type": order_type,
            "price": price,
            "quantity": quantity
        })
    };

    let resp = app.place_order_raw(&order("LIMIT", 1_000_000_001, 1)).await;
    assert_eq!(resp.status(), StatusCode::BAD_REQUEST);
    let body = resp.text().await.unwrap();
    assert!(
        body.contains("Price must not exceed 1000000000"),
        "price message names its bound: {body}"
    );

    let resp = app.place_order_raw(&order("LIMIT", 50000, 1_000_001)).await;
    assert_eq!(resp.status(), StatusCode::BAD_REQUEST);
    let body = resp.text().await.unwrap();
    assert!(
        body.contains("Quantity must not exceed 1000000"),
        "quantity message names its bound: {body}"
    );

    let resp = app.place_order_raw(&order("MARKET", 0, 1_000_001)).await;
    assert_eq!(resp.status(), StatusCode::BAD_REQUEST);
    let body = resp.text().await.unwrap();
    assert!(
        body.contains("Quantity must not exceed 1000000"),
        "market quantity message names its bound: {body}"
    );

    let resp = app
        .place_order_raw(&order("LIMIT", 1_000_000_000, 1_000_000))
        .await;
    assert!(
        resp.status().is_success(),
        "bounds are inclusive: {}",
        resp.status()
    );

    let resp = app.place_order_raw(&order("LIMIT", i64::MAX, 2)).await;
    assert_eq!(resp.status(), StatusCode::BAD_REQUEST);

    // The server still answers.
    let resp = app.place_order_raw(&order("LIMIT", 50000, 1)).await;
    assert!(resp.status().is_success(), "{}", resp.status());
}

#[tokio::test]
async fn test_position_over_quantity_bound_can_be_closed() {
    let app = TestApp::spawn().await;
    let symbol = "BTC-USD";
    let maker = app.create_user_success("bound_maker").await;
    let trader = app.create_user_success("bound_trader").await;

    for _ in 0..2 {
        app.place_limit_order_as(&maker.id, symbol, OrderSide::Sell, 5000000, 1_000_000)
            .await;
        app.place_limit_order_as(&maker.id, symbol, OrderSide::Buy, 4900000, 1_000_000)
            .await;
    }

    // Two orders, each within the bound, build a position over it.
    for _ in 0..2 {
        let (status, _) = app
            .place_limit_order_as(&trader.id, symbol, OrderSide::Buy, 5000000, 1_000_000)
            .await;
        assert_eq!(status, StatusCode::CREATED);
    }
    let positions = app.get_positions_as(&trader.id).await;
    assert_eq!(positions[0].quantity, 2_000_000);

    // Closing it is not a client-sized order: the quantity bound does not apply.
    let close_res = app.close_position_success(&trader.id, symbol).await;
    assert_eq!(close_res.closed_quantity, 2_000_000);
    assert_eq!(close_res.order.status, OrderStatus::Filled);
    assert!(app.get_positions_as(&trader.id).await.is_empty());
}

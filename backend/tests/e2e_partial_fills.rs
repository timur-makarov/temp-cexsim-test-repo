pub mod testkit;

use axum::http::StatusCode;
use market::domains::order::model::{OrderSide, OrderStatus};
use testkit::TestApp;

#[tokio::test]
async fn test_exact_limit_order_match() {
    let app = TestApp::spawn().await;

    // Resting SELL order: 10 @ 5000
    let (sell_status, sell_resp) = app
        .place_limit_order("BTC-USD", OrderSide::Sell, 5000, 10)
        .await;
    assert_eq!(sell_status, StatusCode::CREATED);
    assert_eq!(sell_resp.order.status, OrderStatus::Open);
    assert!(sell_resp.trades.is_empty());

    // Incoming BUY order: 10 @ 5000 (Exact match)
    let (buy_status, buy_resp) = app
        .place_limit_order("BTC-USD", OrderSide::Buy, 5000, 10)
        .await;
    assert_eq!(buy_status, StatusCode::CREATED);
    assert_eq!(buy_resp.order.status, OrderStatus::Filled);
    assert_eq!(buy_resp.order.filled_quantity, 10);
    assert_eq!(buy_resp.order.remaining_quantity, 0);
    assert_eq!(buy_resp.trades.len(), 1);

    let trade = &buy_resp.trades[0];
    assert_eq!(trade.price, 5000);
    assert_eq!(trade.quantity, 10);
    assert_eq!(trade.buy_order_id, buy_resp.order.id);
    assert_eq!(trade.sell_order_id, sell_resp.order.id);
    assert_eq!(trade.taker_side, OrderSide::Buy);

    // Verify resting order is also now FILLED
    let resting_updated = app.get_order_success(&sell_resp.order.id).await;
    assert_eq!(resting_updated.status, OrderStatus::Filled);
    assert_eq!(resting_updated.filled_quantity, 10);
    assert_eq!(resting_updated.remaining_quantity, 0);
}

#[tokio::test]
async fn test_partial_fill_resting_maker_order() {
    let app = TestApp::spawn().await;

    // Resting SELL: 10 @ 5000
    let (_, sell_resp) = app
        .place_limit_order("BTC-USD", OrderSide::Sell, 5000, 10)
        .await;

    // Incoming BUY: 4 @ 5000 (Taker fully filled, maker partially filled)
    let (buy_status, buy_resp) = app
        .place_limit_order("BTC-USD", OrderSide::Buy, 5000, 4)
        .await;
    assert_eq!(buy_status, StatusCode::CREATED);
    assert_eq!(buy_resp.order.status, OrderStatus::Filled);
    assert_eq!(buy_resp.order.filled_quantity, 4);
    assert_eq!(buy_resp.order.remaining_quantity, 0);
    assert_eq!(buy_resp.trades.len(), 1);
    assert_eq!(buy_resp.trades[0].quantity, 4);

    // Verify maker order state
    let resting_updated = app.get_order_success(&sell_resp.order.id).await;
    assert_eq!(resting_updated.status, OrderStatus::PartiallyFilled);
    assert_eq!(resting_updated.filled_quantity, 4);
    assert_eq!(resting_updated.remaining_quantity, 6);
}

#[tokio::test]
async fn test_partial_fill_incoming_taker_order() {
    let app = TestApp::spawn().await;

    // Resting SELL: 4 @ 5000
    let (_, sell_resp) = app
        .place_limit_order("BTC-USD", OrderSide::Sell, 5000, 4)
        .await;

    // Incoming BUY: 10 @ 5000 (Taker partially filled, maker fully filled)
    let (buy_status, buy_resp) = app
        .place_limit_order("BTC-USD", OrderSide::Buy, 5000, 10)
        .await;
    assert_eq!(buy_status, StatusCode::CREATED);
    assert_eq!(buy_resp.order.status, OrderStatus::PartiallyFilled);
    assert_eq!(buy_resp.order.filled_quantity, 4);
    assert_eq!(buy_resp.order.remaining_quantity, 6);
    assert_eq!(buy_resp.trades.len(), 1);
    assert_eq!(buy_resp.trades[0].quantity, 4);

    // Maker is FILLED
    let resting_updated = app.get_order_success(&sell_resp.order.id).await;
    assert_eq!(resting_updated.status, OrderStatus::Filled);
    assert_eq!(resting_updated.filled_quantity, 4);
    assert_eq!(resting_updated.remaining_quantity, 0);
}

#[tokio::test]
async fn test_multi_level_order_book_sweep_and_price_time_priority() {
    let app = TestApp::spawn().await;

    // Resting Asks across price levels:
    // Ask 1: 5 @ 100 (Created first)
    // Ask 2: 5 @ 100 (Created second)
    // Ask 3: 10 @ 105 (Higher price)
    let (_, ask1) = app
        .place_limit_order("BTC-USD", OrderSide::Sell, 100, 5)
        .await;
    tokio::time::sleep(tokio::time::Duration::from_millis(5)).await;
    let (_, ask2) = app
        .place_limit_order("BTC-USD", OrderSide::Sell, 100, 5)
        .await;
    tokio::time::sleep(tokio::time::Duration::from_millis(5)).await;
    let (_, ask3) = app
        .place_limit_order("BTC-USD", OrderSide::Sell, 105, 10)
        .await;

    // Incoming BUY: 12 @ 105 (Crosses spread to fill Ask 1 (5 @ 100), Ask 2 (5 @ 100), and partial Ask 3 (2 @ 105))
    let (buy_status, buy_resp) = app
        .place_limit_order("BTC-USD", OrderSide::Buy, 105, 12)
        .await;

    assert_eq!(buy_status, StatusCode::CREATED);
    assert_eq!(buy_resp.order.status, OrderStatus::Filled);
    assert_eq!(buy_resp.order.filled_quantity, 12);
    assert_eq!(buy_resp.order.remaining_quantity, 0);
    assert_eq!(buy_resp.trades.len(), 3);

    // Trade 1: matched Ask 1 (5 @ 100)
    assert_eq!(buy_resp.trades[0].sell_order_id, ask1.order.id);
    assert_eq!(buy_resp.trades[0].price, 100);
    assert_eq!(buy_resp.trades[0].quantity, 5);

    // Trade 2: matched Ask 2 (5 @ 100)
    assert_eq!(buy_resp.trades[1].sell_order_id, ask2.order.id);
    assert_eq!(buy_resp.trades[1].price, 100);
    assert_eq!(buy_resp.trades[1].quantity, 5);

    // Trade 3: matched Ask 3 (2 @ 105)
    assert_eq!(buy_resp.trades[2].sell_order_id, ask3.order.id);
    assert_eq!(buy_resp.trades[2].price, 105);
    assert_eq!(buy_resp.trades[2].quantity, 2);

    // Verify resting order states:
    let ask1_up = app.get_order_success(&ask1.order.id).await;
    assert_eq!(ask1_up.status, OrderStatus::Filled);

    let ask2_up = app.get_order_success(&ask2.order.id).await;
    assert_eq!(ask2_up.status, OrderStatus::Filled);

    let ask3_up = app.get_order_success(&ask3.order.id).await;
    assert_eq!(ask3_up.status, OrderStatus::PartiallyFilled);
    assert_eq!(ask3_up.filled_quantity, 2);
    assert_eq!(ask3_up.remaining_quantity, 8);
}

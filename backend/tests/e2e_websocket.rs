pub mod testkit;

use futures_util::StreamExt;
use market::domains::market::dto::WsSnapshotPayload;
use market::domains::order::model::OrderSide;
use std::time::Duration;
use testkit::TestApp;
use tokio::time::timeout;
use tokio_tungstenite::connect_async;

#[tokio::test]
async fn test_websocket_stream_depth_and_trades() {
    let app = TestApp::spawn().await;
    let symbol = "BTC-USD";

    // Setup maker orders
    let user_a = app.create_user_success("ws_maker_a").await;
    let user_b = app.create_user_success("ws_maker_b").await;

    // Mid price around 50,000.00
    app.place_limit_order_as(&user_a.id, symbol, OrderSide::Buy, 5000000, 10)
        .await;
    app.place_limit_order_as(&user_b.id, symbol, OrderSide::Sell, 5001000, 10)
        .await;

    // Execute a trade
    app.place_limit_order_as(&user_a.id, symbol, OrderSide::Buy, 5001000, 3)
        .await;

    // Place an out-of-bounds order (> 2% above mid = > 51,000.00)
    app.place_limit_order_as(&user_b.id, symbol, OrderSide::Sell, 5500000, 50)
        .await;
    // Place an out-of-bounds order (< 2% below mid = < 49,000.00)
    app.place_limit_order_as(&user_a.id, symbol, OrderSide::Buy, 4500000, 50)
        .await;

    let ws_url = format!(
        "{}/api/v1/ws/{}",
        app.base_url.replace("http", "ws"),
        symbol
    );

    let (ws_stream, _) = connect_async(&ws_url)
        .await
        .expect("Failed to connect to WebSocket stream");

    let (_, mut read) = ws_stream.split();

    // Read the first 500ms frame
    let msg = timeout(Duration::from_secs(4), read.next())
        .await
        .expect("WebSocket timed out waiting for message")
        .expect("Stream ended unexpectedly")
        .expect("WebSocket error receiving frame");

    let text = msg.to_text().expect("Message is not text");
    let snapshot: WsSnapshotPayload =
        serde_json::from_str(text).expect("Failed to deserialize WsSnapshotPayload from WS frame");

    assert_eq!(snapshot.r#type, "snapshot");
    assert_eq!(snapshot.symbol, symbol);
    assert!(snapshot.depth.mid_price >= 5000000);
    assert!(!snapshot.depth.bids.is_empty());
    assert!(!snapshot.depth.asks.is_empty());

    // Verify +-2% clipping: no bids < 49,000.00 and no asks > 51,010.00
    for bid in &snapshot.depth.bids {
        assert!(bid.price >= (snapshot.depth.mid_price as f64 * 0.98).floor() as i64);
        assert_ne!(bid.price, 4500000, "Out of bounds bid was not filtered");
    }

    for ask in &snapshot.depth.asks {
        assert!(ask.price <= (snapshot.depth.mid_price as f64 * 1.02).ceil() as i64);
        assert_ne!(ask.price, 5500000, "Out of bounds ask was not filtered");
    }

    // Verify recent executed trade is present
    assert_eq!(snapshot.trades.len(), 1);
    assert_eq!(snapshot.trades[0].price, 5001000);
    assert_eq!(snapshot.trades[0].quantity, 3);
}

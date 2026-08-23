mod testkit;

use axum::http::StatusCode;
use futures_util::StreamExt;
use market::domains::order::dto::WsUserSnapshotPayload;
use market::domains::order::model::{OrderSide, OrderStatus, OrderType, PositionSide};
use testkit::TestApp;

#[tokio::test]
async fn test_market_order_persistence_and_subsequent_match() {
    let app = TestApp::spawn().await;
    let symbol = "BTC-USD";

    let maker = app.create_user_success("maker_bob").await;
    let taker = app.create_user_success("taker_alice").await;

    // 1. Maker places 2 resting sell limit orders
    // Level 1: 5 @ 50,000
    // Level 2: 5 @ 50,100
    let (s1, _) = app
        .place_limit_order_as(&maker.id, symbol, OrderSide::Sell, 5000000, 5)
        .await;
    assert_eq!(s1, StatusCode::CREATED);

    let (s2, _) = app
        .place_limit_order_as(&maker.id, symbol, OrderSide::Sell, 5010000, 5)
        .await;
    assert_eq!(s2, StatusCode::CREATED);

    // 2. Taker places a Market Buy order for quantity 8 (sweeps level 1 completely, and takes 3 from level 2)
    let (s_market, market_resp) = app
        .place_market_order_as(&taker.id, symbol, OrderSide::Buy, 8)
        .await;
    assert_eq!(s_market, StatusCode::CREATED);
    assert_eq!(market_resp.order.order_type, OrderType::Market);
    assert_eq!(market_resp.order.status, OrderStatus::Filled);
    assert_eq!(market_resp.order.filled_quantity, 8);
    assert_eq!(market_resp.trades.len(), 2);
    assert_eq!(market_resp.trades[0].quantity, 5);
    assert_eq!(market_resp.trades[0].price, 5000000);
    assert_eq!(market_resp.trades[1].quantity, 3);
    assert_eq!(market_resp.trades[1].price, 5010000);

    // 3. Taker places another Market Buy for quantity 10 when only 2 remain on book.
    // Order must remain PARTIALLY_FILLED (persistent until filled), NOT cancelled!
    let (s_market_2, market_resp_2) = app
        .place_market_order_as(&taker.id, symbol, OrderSide::Buy, 10)
        .await;
    assert_eq!(s_market_2, StatusCode::CREATED);
    assert_eq!(market_resp_2.order.filled_quantity, 2);
    assert_eq!(market_resp_2.order.remaining_quantity, 8);
    assert_eq!(market_resp_2.order.status, OrderStatus::PartiallyFilled);

    // 4. Maker places a new Sell Limit order for 8 @ 50,200.
    // The resting Market Buy order gets matched with priority and fully filled!
    let (s_maker_fill, maker_fill_resp) = app
        .place_limit_order_as(&maker.id, symbol, OrderSide::Sell, 5020000, 8)
        .await;
    assert_eq!(s_maker_fill, StatusCode::CREATED);
    assert_eq!(maker_fill_resp.trades.len(), 1);
    assert_eq!(maker_fill_resp.trades[0].quantity, 8);
    assert_eq!(maker_fill_resp.trades[0].price, 5020000);

    // 5. Verify Taker's market order is now FILLED
    let taker_order_updated = app
        .get_order_as(&taker.id, &market_resp_2.order.id)
        .await;
    assert_eq!(taker_order_updated.0, StatusCode::OK);
    let taker_order_final: market::domains::order::dto::OrderResponse =
        taker_order_updated.1.json().await.unwrap();
    assert_eq!(taker_order_final.status, OrderStatus::Filled);
    assert_eq!(taker_order_final.filled_quantity, 10);
    assert_eq!(taker_order_final.remaining_quantity, 0);
}

#[tokio::test]
async fn test_user_orders_and_trades_queries() {
    let app = TestApp::spawn().await;
    let symbol = "BTC-USD";

    let alice = app.create_user_success("alice_trader").await;
    let bob = app.create_user_success("bob_trader").await;

    // Alice places a resting Buy Limit order
    let (_, alice_order) = app
        .place_limit_order_as(&alice.id, symbol, OrderSide::Buy, 4800000, 10)
        .await;

    // Bob places a crossing Sell Limit order for 4
    let (_, _bob_order) = app
        .place_limit_order_as(&bob.id, symbol, OrderSide::Sell, 4800000, 4)
        .await;

    // Check Alice's active orders
    let alice_open_orders = app
        .list_orders_as(&alice.id, Some("PARTIALLY_FILLED"))
        .await;
    assert_eq!(alice_open_orders.len(), 1);
    assert_eq!(alice_open_orders[0].id, alice_order.order.id);
    assert_eq!(alice_open_orders[0].filled_quantity, 4);
    assert_eq!(alice_open_orders[0].remaining_quantity, 6);

    // Check Alice's trades history
    let alice_trades = app.list_user_trades_as(&alice.id).await;
    assert_eq!(alice_trades.len(), 1);
    assert_eq!(alice_trades[0].quantity, 4);
    assert_eq!(alice_trades[0].price, 4800000);
    assert_eq!(alice_trades[0].buyer_user_id, alice.id);

    // Check Bob's trades history
    let bob_trades = app.list_user_trades_as(&bob.id).await;
    assert_eq!(bob_trades.len(), 1);
    assert_eq!(bob_trades[0].id, alice_trades[0].id);
    assert_eq!(bob_trades[0].seller_user_id, bob.id);
}

#[tokio::test]
async fn test_bulk_cancel_all_orders() {
    let app = TestApp::spawn().await;
    let symbol = "BTC-USD";
    let user = app.create_user_success("bulk_canceller").await;

    // Place 3 resting limit orders
    app.place_limit_order_as(&user.id, symbol, OrderSide::Buy, 4500000, 2)
        .await;
    app.place_limit_order_as(&user.id, symbol, OrderSide::Buy, 4400000, 3)
        .await;
    app.place_limit_order_as(&user.id, symbol, OrderSide::Sell, 5500000, 4)
        .await;

    // Check 3 orders are open
    let open_orders = app.list_orders_as(&user.id, Some("OPEN")).await;
    assert_eq!(open_orders.len(), 3);

    // Cancel all open orders for user
    let (status, cancel_res) = app.cancel_all_orders_as(&user.id, Some(symbol)).await;
    assert_eq!(status, StatusCode::OK);
    assert_eq!(cancel_res.cancelled_count, 3);
    assert_eq!(cancel_res.orders.len(), 3);

    // Verify all are cancelled
    let open_orders_after = app.list_orders_as(&user.id, Some("OPEN")).await;
    assert_eq!(open_orders_after.len(), 0);
}

#[tokio::test]
async fn test_close_position_creates_position_history() {
    let app = TestApp::spawn().await;
    let symbol = "BTC-USD";

    let maker = app.create_user_success("maker_lp").await;
    let trader = app.create_user_success("position_trader").await;

    // 1. Maker seeds the order book with liquidity on both sides
    app.place_limit_order_as(&maker.id, symbol, OrderSide::Sell, 5000000, 20)
        .await;
    app.place_limit_order_as(&maker.id, symbol, OrderSide::Buy, 4900000, 20)
        .await;

    // 2. Trader buys 7 BTC -> opens Long +7 position
    let (buy_status, _) = app
        .place_limit_order_as(&trader.id, symbol, OrderSide::Buy, 5000000, 7)
        .await;
    assert_eq!(buy_status, StatusCode::CREATED);

    let positions = app.get_positions_as(&trader.id).await;
    assert_eq!(positions.len(), 1);
    assert_eq!(positions[0].symbol, symbol);
    assert_eq!(positions[0].side, PositionSide::Long);
    assert_eq!(positions[0].quantity, 7);
    assert_eq!(positions[0].entry_price, 5000000);

    // 3. Close the Long position (triggers market Sell for 7 BTC against maker's resting buy @ 49,000)
    let close_res = app.close_position_success(&trader.id, symbol).await;
    assert_eq!(close_res.symbol, symbol);
    assert_eq!(close_res.closed_quantity, 7);
    assert_eq!(close_res.order.side, OrderSide::Sell);
    assert_eq!(close_res.order.status, OrderStatus::Filled);

    // Verify active position is now deleted/flat
    let positions_after = app.get_positions_as(&trader.id).await;
    assert_eq!(positions_after.len(), 0);

    // Verify Position History record is recorded with realized PnL
    let history = app
        .get_position_history_as(&trader.id, Some(symbol))
        .await;
    assert_eq!(history.len(), 1);
    assert_eq!(history[0].symbol, symbol);
    assert_eq!(history[0].side, PositionSide::Long);
    assert_eq!(history[0].quantity, 7);
    assert_eq!(history[0].entry_price, 5000000);
    assert_eq!(history[0].exit_price, 4900000);
    assert_eq!(history[0].realized_pnl, 7 * (4900000 - 5000000)); // -700,000 cents ($ -7,000.00)

    // 4. Closing an already flat position returns 400 Bad Request
    let (err_status, _) = app.close_position_as(&trader.id, symbol).await;
    assert_eq!(err_status, StatusCode::BAD_REQUEST);
}

#[tokio::test]
async fn test_resting_maker_fill_updates_maker_position() {
    let app = TestApp::spawn().await;
    let symbol = "ETH-USD";

    let maker = app.create_user_success("maker_passive").await;
    let taker = app.create_user_success("taker_active").await;

    // 1. Maker places a resting Limit Buy order for 10 @ $3,000.00
    app.place_limit_order_as(&maker.id, symbol, OrderSide::Buy, 300000, 10)
        .await;

    // Maker has no position yet (order is still resting unfilled)
    let maker_pos_init = app.get_positions_as(&maker.id).await;
    assert_eq!(maker_pos_init.len(), 0);

    // 2. Taker sells 6 @ $3,000.00 against maker's resting order
    app.place_limit_order_as(&taker.id, symbol, OrderSide::Sell, 300000, 6)
        .await;

    // Maker's position must now be updated to Long 6 @ $3,000.00!
    let maker_pos_filled = app.get_positions_as(&maker.id).await;
    assert_eq!(maker_pos_filled.len(), 1);
    assert_eq!(maker_pos_filled[0].symbol, symbol);
    assert_eq!(maker_pos_filled[0].side, PositionSide::Long);
    assert_eq!(maker_pos_filled[0].quantity, 6);
    assert_eq!(maker_pos_filled[0].entry_price, 300000);

    // Taker's position must be Short 6 @ $3,000.00!
    let taker_pos = app.get_positions_as(&taker.id).await;
    assert_eq!(taker_pos.len(), 1);
    assert_eq!(taker_pos[0].side, PositionSide::Short);
    assert_eq!(taker_pos[0].quantity, 6);
    assert_eq!(taker_pos[0].entry_price, 300000);
}

#[tokio::test]
async fn test_user_websocket_stream_snapshots() {
    let app = TestApp::spawn().await;
    let symbol = "BTC-USD";
    let user = app.create_user_success("ws_user_trader").await;
    let counterparty = app.create_user_success("ws_counterparty").await;

    // Provide liquidity and execute a trade so the user has a position and trade
    app.place_limit_order_as(&counterparty.id, symbol, OrderSide::Sell, 5000000, 5)
        .await;
    app.place_limit_order_as(&user.id, symbol, OrderSide::Buy, 5000000, 2)
        .await;
    // User also has a resting limit order
    app.place_limit_order_as(&user.id, symbol, OrderSide::Buy, 4800000, 3)
        .await;

    // Connect to User WebSocket stream
    let mut ws = app.connect_user_ws(&user.id).await;

    // Read initial snapshot from WS stream
    let msg = ws
        .next()
        .await
        .expect("Expected WS message")
        .expect("WS error");
    let text = msg.to_text().expect("Expected text message");
    let snapshot: WsUserSnapshotPayload =
        serde_json::from_str(text).expect("Failed to parse user snapshot");

    assert_eq!(snapshot.r#type, "user_snapshot");
    assert_eq!(snapshot.positions.len(), 1);
    assert_eq!(snapshot.positions[0].symbol, symbol);
    assert_eq!(snapshot.positions[0].side, PositionSide::Long);
    assert_eq!(snapshot.positions[0].quantity, 2);

    assert_eq!(snapshot.open_orders.len(), 1);
    assert_eq!(snapshot.open_orders[0].price, 4800000);
    assert_eq!(snapshot.open_orders[0].remaining_quantity, 3);

    assert_eq!(snapshot.trades.len(), 1);
    assert_eq!(snapshot.trades[0].quantity, 2);
}

#[tokio::test]
async fn test_ethereum_address_user_websocket_stream_snapshots() {
    let app = TestApp::spawn().await;
    let symbol = "BTC-USD";
    // Mixed-case Ethereum address typical of Web3 wallets
    let eth_user_addr = "0x90F79bf6EB2c4f870365E785982E1f101E93b906";
    let counterparty_addr = "0xAbCdEf1234567890AbCdEf1234567890AbCdEf12";

    // Provide liquidity and execute a trade
    app.place_limit_order_as(counterparty_addr, symbol, OrderSide::Sell, 5000000, 5)
        .await;
    app.place_limit_order_as(eth_user_addr, symbol, OrderSide::Buy, 5000000, 2)
        .await;
    // User also has a resting limit order
    app.place_limit_order_as(eth_user_addr, symbol, OrderSide::Buy, 4800000, 3)
        .await;

    // 1. Test connect via Path with mixed-case address
    let mut ws = app.connect_user_ws(eth_user_addr).await;
    let msg = ws
        .next()
        .await
        .expect("Expected WS message")
        .expect("WS error");
    let text = msg.to_text().expect("Expected text message");
    let snapshot: WsUserSnapshotPayload =
        serde_json::from_str(text).expect("Failed to parse user snapshot");

    assert_eq!(snapshot.r#type, "user_snapshot");
    assert_eq!(snapshot.positions.len(), 1);
    assert_eq!(snapshot.positions[0].symbol, symbol);
    assert_eq!(snapshot.positions[0].side, PositionSide::Long);
    assert_eq!(snapshot.positions[0].quantity, 2);

    assert_eq!(snapshot.open_orders.len(), 1);
    assert_eq!(snapshot.open_orders[0].price, 4800000);
    assert_eq!(snapshot.open_orders[0].remaining_quantity, 3);

    assert_eq!(snapshot.trades.len(), 1);
    assert_eq!(snapshot.trades[0].quantity, 2);

    // 2. Test connect via Query param with mixed-case address
    let mut ws_query = app.connect_user_ws_query(eth_user_addr).await;
    let msg_query = ws_query
        .next()
        .await
        .expect("Expected WS query message")
        .expect("WS error");
    let text_query = msg_query.to_text().expect("Expected text message");
    let snapshot_query: WsUserSnapshotPayload =
        serde_json::from_str(text_query).expect("Failed to parse user snapshot from query");

    assert_eq!(snapshot_query.r#type, "user_snapshot");
    assert_eq!(snapshot_query.positions.len(), 1);
    assert_eq!(snapshot_query.open_orders.len(), 1);
    assert_eq!(snapshot_query.trades.len(), 1);
}

#[tokio::test]
async fn test_multi_level_sweep_position_close_creates_single_history_record() {
    let app = TestApp::spawn().await;
    let symbol = "BTC-USD";

    let maker = app.create_user_success("maker_multi").await;
    let trader = app.create_user_success("trader_multi").await;

    // 1. Initial liquidity and trader opens Long 10 BTC @ 50,000
    app.place_limit_order_as(&maker.id, symbol, OrderSide::Sell, 5000000, 10)
        .await;
    app.place_limit_order_as(&trader.id, symbol, OrderSide::Buy, 5000000, 10)
        .await;

    let pos = app.get_positions_as(&trader.id).await;
    assert_eq!(pos.len(), 1);
    assert_eq!(pos[0].quantity, 10);
    assert_eq!(pos[0].entry_price, 5000000);

    // 2. Maker places 2 resting Buy orders at different prices
    // Level 1: 4 @ 52,000
    // Level 2: 6 @ 53,000
    app.place_limit_order_as(&maker.id, symbol, OrderSide::Buy, 5200000, 4)
        .await;
    app.place_limit_order_as(&maker.id, symbol, OrderSide::Buy, 5300000, 6)
        .await;

    // 3. Trader closes position with Close Position endpoint (triggers Market Sell for 10)
    let close_res = app.close_position_success(&trader.id, symbol).await;
    assert_eq!(close_res.symbol, symbol);
    assert_eq!(close_res.closed_quantity, 10);
    assert_eq!(close_res.trades.len(), 2);

    // Verify positions tab has 0 active positions
    let pos_after = app.get_positions_as(&trader.id).await;
    assert_eq!(pos_after.len(), 0);

    // CRITICAL: Verify Position History has EXACTLY 1 consolidated record (not 2 records for the 2 trades)
    let history = app
        .get_position_history_as(&trader.id, Some(symbol))
        .await;
    assert_eq!(
        history.len(),
        1,
        "Expected exactly 1 closed position record"
    );
    assert_eq!(history[0].symbol, symbol);
    assert_eq!(history[0].side, PositionSide::Long);
    assert_eq!(history[0].quantity, 10);
    assert_eq!(history[0].entry_price, 5000000);
    // Weighted avg exit price: (6 * 5300000 + 4 * 5200000) / 10 = (31800000 + 20800000) / 10 = 5260000
    assert_eq!(history[0].exit_price, 5260000);
    // Realized PnL: 6 * (5300000 - 5000000) + 4 * (5200000 - 5000000) = 1800000 + 800000 = 2600000
    assert_eq!(history[0].realized_pnl, 2600000);

    // Verify Trade History has individual trades
    let trades = app.list_user_trades_as(&trader.id).await;
    assert_eq!(trades.len(), 3); // 1 open trade + 2 close trades
}

#[tokio::test]
async fn test_partial_closes_accumulate_into_single_final_position_history() {
    let app = TestApp::spawn().await;
    let symbol = "BTC-USD";

    let maker = app.create_user_success("maker_partial").await;
    let trader = app.create_user_success("trader_partial").await;

    // 1. Trader opens Long 10 BTC @ 50,000
    app.place_limit_order_as(&maker.id, symbol, OrderSide::Sell, 5000000, 10)
        .await;
    app.place_limit_order_as(&trader.id, symbol, OrderSide::Buy, 5000000, 10)
        .await;

    // 2. Maker places Buy 4 @ 52,000
    app.place_limit_order_as(&maker.id, symbol, OrderSide::Buy, 5200000, 4)
        .await;

    // Trader sells 4 @ 52,000 (Partial close)
    app.place_limit_order_as(&trader.id, symbol, OrderSide::Sell, 5200000, 4)
        .await;

    // Active position must still be open with quantity 6
    let pos_mid = app.get_positions_as(&trader.id).await;
    assert_eq!(pos_mid.len(), 1);
    assert_eq!(pos_mid[0].quantity, 6);
    assert_eq!(pos_mid[0].entry_price, 5000000);

    // Position history must be EMPTY because position is still active/open
    let hist_mid = app
        .get_position_history_as(&trader.id, Some(symbol))
        .await;
    assert_eq!(
        hist_mid.len(),
        0,
        "Position is still open, no history record expected yet"
    );

    // 3. Maker places Buy 6 @ 54,000
    app.place_limit_order_as(&maker.id, symbol, OrderSide::Buy, 5400000, 6)
        .await;

    // Trader sells remaining 6 (Full close)
    app.place_limit_order_as(&trader.id, symbol, OrderSide::Sell, 5400000, 6)
        .await;

    // Active position is now flat
    let pos_final = app.get_positions_as(&trader.id).await;
    assert_eq!(pos_final.len(), 0);

    // Position history must now have EXACTLY 1 consolidated record for the full 10 BTC position
    let hist_final = app
        .get_position_history_as(&trader.id, Some(symbol))
        .await;
    assert_eq!(hist_final.len(), 1);
    assert_eq!(hist_final[0].quantity, 10);
    assert_eq!(hist_final[0].entry_price, 5000000);
    // Weighted exit price: (4 * 5200000 + 6 * 5400000) / 10 = (20800000 + 32400000) / 10 = 5320000
    assert_eq!(hist_final[0].exit_price, 5320000);
    // Realized PnL: 4 * (5200000 - 5000000) + 6 * (5400000 - 5000000) = 800000 + 2400000 = 3200000
    assert_eq!(hist_final[0].realized_pnl, 3200000);
}

#[tokio::test]
async fn test_short_position_closure_and_realized_pnl() {
    let app = TestApp::spawn().await;
    let symbol = "ETH-USD";

    let maker = app.create_user_success("maker_short").await;
    let trader = app.create_user_success("trader_short").await;

    // 1. Trader opens Short 10 ETH @ $3,000.00 (300000 cents)
    app.place_limit_order_as(&maker.id, symbol, OrderSide::Buy, 300000, 10)
        .await;
    app.place_limit_order_as(&trader.id, symbol, OrderSide::Sell, 300000, 10)
        .await;

    let pos = app.get_positions_as(&trader.id).await;
    assert_eq!(pos.len(), 1);
    assert_eq!(pos[0].side, PositionSide::Short);
    assert_eq!(pos[0].quantity, 10);
    assert_eq!(pos[0].entry_price, 300000);

    // 2. Maker places 2 resting Sell limit orders at lower prices:
    // 4 @ $2,900.00 (290000 cents)
    // 6 @ $2,800.00 (280000 cents)
    app.place_limit_order_as(&maker.id, symbol, OrderSide::Sell, 290000, 4)
        .await;
    app.place_limit_order_as(&maker.id, symbol, OrderSide::Sell, 280000, 6)
        .await;

    // 3. Trader closes the Short position (triggers Market Buy for 10)
    let close_res = app.close_position_success(&trader.id, symbol).await;
    assert_eq!(close_res.symbol, symbol);
    assert_eq!(close_res.closed_quantity, 10);

    // Active position is now 0
    let pos_after = app.get_positions_as(&trader.id).await;
    assert_eq!(pos_after.len(), 0);

    // Verify 1 Position History record
    let history = app
        .get_position_history_as(&trader.id, Some(symbol))
        .await;
    assert_eq!(history.len(), 1);
    assert_eq!(history[0].side, PositionSide::Short);
    assert_eq!(history[0].quantity, 10);
    assert_eq!(history[0].entry_price, 300000);
    // Weighted exit price: (6 * 280000 + 4 * 290000) / 10 = (1680000 + 1160000) / 10 = 284000
    assert_eq!(history[0].exit_price, 284000);
    // Realized PnL: 4 * (300000 - 290000) + 6 * (300000 - 280000) = 40000 + 120000 = 160000 ($1,600.00)
    assert_eq!(history[0].realized_pnl, 160000);
}

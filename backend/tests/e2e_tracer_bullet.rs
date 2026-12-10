pub mod testkit;

use axum::http::StatusCode;
use market::domains::order::model::{OrderSide, OrderStatus, OrderType};
use testkit::TestApp;

#[tokio::test]
async fn test_tracer_bullet_order_creation_and_retrieval() {
    let app = TestApp::spawn().await;

    // 1. Health check verification
    let (health_status, health_body) = app.get_health().await;
    assert_eq!(health_status, StatusCode::OK);
    assert_eq!(health_body.status, "OK");
    assert_eq!(health_body.database, "CONNECTED");

    // 2. Swagger UI endpoint verification
    let swagger_status = app.get_swagger_ui().await;
    assert_eq!(swagger_status, StatusCode::OK);

    // 3. Place initial Limit Buy order (Tracer Bullet)
    let (status, place_resp) = app
        .place_limit_order("BTC-USD", OrderSide::Buy, 5000000, 10)
        .await;

    assert_eq!(status, StatusCode::CREATED);
    assert_eq!(place_resp.order.symbol, "BTC-USD");
    assert_eq!(place_resp.order.side, OrderSide::Buy);
    assert_eq!(place_resp.order.order_type, OrderType::Limit);
    assert_eq!(place_resp.order.price, 5000000);
    assert_eq!(place_resp.order.quantity, 10);
    assert_eq!(place_resp.order.filled_quantity, 0);
    assert_eq!(place_resp.order.remaining_quantity, 10);
    assert_eq!(place_resp.order.status, OrderStatus::Open);
    assert!(place_resp.trades.is_empty());

    // 4. Retrieve placed order via GET /api/v1/orders/{id}
    let order_id = place_resp.order.id;
    let fetched = app.get_order_success(&order_id).await;

    assert_eq!(fetched.id, order_id);
    assert_eq!(fetched.symbol, "BTC-USD");
    assert_eq!(fetched.price, 5000000);
    assert_eq!(fetched.remaining_quantity, 10);
    assert_eq!(fetched.status, OrderStatus::Open);
}

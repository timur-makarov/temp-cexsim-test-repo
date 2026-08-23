use utoipa::openapi::security::{HttpAuthScheme, HttpBuilder, SecurityScheme};
use utoipa::{Modify, OpenApi};

pub struct SecurityAddon;

impl Modify for SecurityAddon {
    fn modify(&self, openapi: &mut utoipa::openapi::OpenApi) {
        if let Some(components) = openapi.components.as_mut() {
            components.add_security_scheme(
                "BearerAuth",
                SecurityScheme::Http(
                    HttpBuilder::new()
                        .scheme(HttpAuthScheme::Bearer)
                        .bearer_format("API_KEY")
                        .build(),
                ),
            );
        }
    }
}

#[derive(OpenApi)]
#[openapi(
    paths(
        crate::domains::user::handler::create_user,
        crate::domains::user::handler::get_me,
        crate::domains::order::handler::place_order,
        crate::domains::order::handler::list_orders,
        crate::domains::order::handler::cancel_all_orders,
        crate::domains::order::handler::get_order,
        crate::domains::order::handler::cancel_order,
        crate::domains::order::handler::close_position,
        crate::domains::order::handler::close_position_body,
        crate::domains::order::handler::get_user_positions,
        crate::domains::order::handler::get_user_position_history,
        crate::domains::order::handler::list_user_trades,
        crate::domains::market::handler::get_orderbook,
        crate::domains::market::handler::get_trades,
        crate::domains::market::handler::get_chart,
        crate::domains::market::handler::health_check,
    ),
    components(
        schemas(
            crate::domains::user::dto::CreateUserRequest,
            crate::domains::user::dto::UserResponse,
            crate::domains::order::dto::PlaceOrderRequest,
            crate::domains::order::dto::PlaceOrderResponse,
            crate::domains::order::dto::OrderResponse,
            crate::domains::order::dto::TradeResponse,
            crate::domains::order::dto::CancelOrderResponse,
            crate::domains::order::dto::CancelAllOrdersResponse,
            crate::domains::order::dto::ClosePositionRequest,
            crate::domains::order::dto::ClosePositionResponse,
            crate::domains::order::dto::PositionResponse,
            crate::domains::order::dto::PositionHistoryResponse,
            crate::domains::order::dto::WsUserSnapshotPayload,
            crate::domains::order::model::OrderSide,
            crate::domains::order::model::OrderType,
            crate::domains::order::model::OrderStatus,
            crate::domains::order::model::PositionSide,
            crate::domains::market::dto::PriceLevel,
            crate::domains::market::dto::OrderBookDepthResponse,
            crate::domains::market::dto::TradeHistoryResponse,
            crate::domains::market::dto::CandlePoint,
            crate::domains::market::dto::HealthResponse,
            crate::error::ErrorResponse,
        )
    ),
    modifiers(&SecurityAddon),
    tags(
        (name = "Users", description = "User registration and profile retrieval"),
        (name = "Orders", description = "Order placement, retrieval, and cancellation"),
        (name = "Positions", description = "Active position tracking and market position closing"),
        (name = "Market", description = "Order book depth, executed trades, and candlestick chart data"),
        (name = "System", description = "Health and diagnostics")
    ),
    info(
        title = "Market Order Book API",
        version = "0.1.0",
        description = "High-performance Order Book backend API with ACID serializable transactions, user authentication, price-time priority matching, and chart aggregation."
    )
)]
pub struct ApiDoc;

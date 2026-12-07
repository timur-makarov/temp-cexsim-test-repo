use super::model::{Order, OrderSide, OrderStatus, OrderType, Trade};
use crate::error::AppError;
use serde::{Deserialize, Serialize};
use utoipa::{IntoParams, ToSchema};

#[derive(Debug, Clone, Serialize, Deserialize, ToSchema)]
pub struct PlaceOrderRequest {
    /// Trading pair symbol, e.g. "BTC-USD"
    #[schema(example = "BTC-USD")]
    pub symbol: String,

    /// Order side: BUY or SELL
    #[schema(example = "BUY")]
    pub side: OrderSide,

    /// Order type: LIMIT or MARKET
    #[schema(example = "LIMIT")]
    pub order_type: OrderType,

    /// Price in integer cents/basis points (e.g. 5000000 for $50,000.00). Optional/ignored for MARKET orders.
    #[schema(example = 5000000)]
    #[serde(default)]
    pub price: i64,

    /// Total order quantity
    #[schema(example = 10)]
    pub quantity: i64,
}

/// Largest accepted order price in integer cents ($10,000,000.00).
pub const MAX_ORDER_PRICE: i64 = 1_000_000_000;
/// Largest accepted order quantity.
pub const MAX_ORDER_QUANTITY: i64 = 1_000_000;

impl PlaceOrderRequest {
    /// Full validation for an order that comes from a client: the basic checks plus the size bounds.
    pub fn validate(&self) -> Result<(), AppError> {
        self.validate_basic()?;
        self.validate_bounds()
    }

    /// Checks that hold for every order, including the internal close-position order.
    pub fn validate_basic(&self) -> Result<(), AppError> {
        if self.symbol.trim().is_empty() {
            return Err(AppError::BadRequest("Symbol cannot be empty".to_string()));
        }
        if self.order_type == OrderType::Limit && self.price <= 0 {
            return Err(AppError::BadRequest(
                "Price must be greater than zero for LIMIT orders".to_string(),
            ));
        }
        if self.quantity <= 0 {
            return Err(AppError::BadRequest(
                "Quantity must be greater than zero".to_string(),
            ));
        }
        Ok(())
    }

    /// Upper bounds on price and quantity; applied to client requests only.
    fn validate_bounds(&self) -> Result<(), AppError> {
        if self.price > MAX_ORDER_PRICE {
            return Err(AppError::BadRequest(format!(
                "Price must not exceed {} (MAX_ORDER_PRICE)",
                MAX_ORDER_PRICE
            )));
        }
        if self.quantity > MAX_ORDER_QUANTITY {
            return Err(AppError::BadRequest(format!(
                "Quantity must not exceed {} (MAX_ORDER_QUANTITY)",
                MAX_ORDER_QUANTITY
            )));
        }
        Ok(())
    }

    /// Calculate 0.01% (1 basis point / 0.0001) tick size for a given reference price.
    pub fn calculate_tick_size_0_01_pct(reference_price: i64) -> i64 {
        (((reference_price as f64) * 0.0001).round() as i64).max(1)
    }

    /// Snap a price to the nearest tick multiple.
    pub fn snap_to_tick(price: i64, tick_size: i64) -> i64 {
        if tick_size <= 1 {
            return price;
        }
        ((price + (tick_size / 2)) / tick_size) * tick_size
    }
}

#[derive(Debug, Clone, Deserialize, IntoParams, ToSchema)]
pub struct ListOrdersQuery {
    pub status: Option<OrderStatus>,
    pub symbol: Option<String>,
    pub limit: Option<i64>,
}

#[derive(Debug, Clone, Deserialize, IntoParams, ToSchema)]
pub struct ListUserTradesQuery {
    pub symbol: Option<String>,
    pub limit: Option<i64>,
}

#[derive(Debug, Clone, Serialize, Deserialize, ToSchema)]
pub struct OrderResponse {
    pub id: String,
    pub user_id: String,
    pub symbol: String,
    pub side: OrderSide,
    pub order_type: OrderType,
    pub price: i64,
    pub quantity: i64,
    pub filled_quantity: i64,
    pub remaining_quantity: i64,
    pub status: OrderStatus,
    pub created_at: i64,
    pub updated_at: i64,
}

impl From<Order> for OrderResponse {
    fn from(order: Order) -> Self {
        Self {
            id: order.id,
            user_id: order.user_id,
            symbol: order.symbol,
            side: order.side,
            order_type: order.order_type,
            price: order.price,
            quantity: order.quantity,
            filled_quantity: order.filled_quantity,
            remaining_quantity: order.remaining_quantity,
            status: order.status,
            created_at: order.created_at,
            updated_at: order.updated_at,
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize, ToSchema)]
pub struct TradeResponse {
    pub id: String,
    pub symbol: String,
    pub buy_order_id: String,
    pub sell_order_id: String,
    pub buyer_user_id: String,
    pub seller_user_id: String,
    pub price: i64,
    pub quantity: i64,
    pub taker_side: OrderSide,
    pub created_at: i64,
}

impl From<Trade> for TradeResponse {
    fn from(trade: Trade) -> Self {
        Self {
            id: trade.id,
            symbol: trade.symbol,
            buy_order_id: trade.buy_order_id,
            sell_order_id: trade.sell_order_id,
            buyer_user_id: trade.buyer_user_id,
            seller_user_id: trade.seller_user_id,
            price: trade.price,
            quantity: trade.quantity,
            taker_side: trade.taker_side,
            created_at: trade.created_at,
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize, ToSchema)]
pub struct PlaceOrderResponse {
    pub order: OrderResponse,
    pub trades: Vec<TradeResponse>,
}

#[derive(Debug, Clone, Serialize, Deserialize, ToSchema)]
pub struct CancelOrderResponse {
    pub order: OrderResponse,
    pub message: String,
}

#[derive(Debug, Clone, Deserialize, IntoParams, ToSchema)]
pub struct CancelAllOrdersQuery {
    /// Optional symbol filter (e.g. "BTC-USD"). If omitted, cancels all open orders for the user across symbols.
    pub symbol: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize, ToSchema)]
pub struct CancelAllOrdersResponse {
    pub cancelled_count: usize,
    pub orders: Vec<OrderResponse>,
    pub message: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, ToSchema)]
pub struct ClosePositionRequest {
    /// Trading pair symbol, e.g. "BTC-USD"
    #[schema(example = "BTC-USD")]
    pub symbol: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, ToSchema)]
pub struct ClosePositionResponse {
    pub symbol: String,
    pub closed_quantity: i64,
    pub order: OrderResponse,
    pub trades: Vec<TradeResponse>,
    pub message: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, ToSchema)]
pub struct PositionResponse {
    pub id: String,
    pub symbol: String,
    pub side: super::model::PositionSide,
    pub quantity: i64,
    pub entry_price: i64,
    pub mark_price: i64,
    pub unrealized_pnl: i64,
    pub unrealized_pnl_pct: f64,
    pub created_at: i64,
    pub updated_at: i64,
}

#[derive(Debug, Clone, Serialize, Deserialize, ToSchema)]
pub struct PositionHistoryResponse {
    pub id: String,
    pub symbol: String,
    pub side: super::model::PositionSide,
    pub quantity: i64,
    pub entry_price: i64,
    pub exit_price: i64,
    pub realized_pnl: i64,
    pub created_at: i64,
    pub closed_at: i64,
}

#[derive(Debug, Clone, Deserialize, IntoParams, ToSchema)]
pub struct ListPositionHistoryQuery {
    pub symbol: Option<String>,
    pub limit: Option<i64>,
}

#[derive(Debug, Clone, Serialize, Deserialize, ToSchema)]
pub struct WsUserSnapshotPayload {
    pub r#type: String,
    pub timestamp: i64,
    pub positions: Vec<PositionResponse>,
    pub position_history: Vec<PositionHistoryResponse>,
    pub open_orders: Vec<OrderResponse>,
    pub trades: Vec<TradeResponse>,
}

use crate::domains::order::dto::TradeResponse;
use serde::{Deserialize, Serialize};
use utoipa::{IntoParams, ToSchema};

#[derive(Debug, Clone, Serialize, Deserialize, ToSchema)]
pub struct PriceLevel {
    /// Price level in integer cents/basis points
    #[schema(example = 5000000)]
    pub price: i64,

    /// Aggregated available quantity at this price
    #[schema(example = 25)]
    pub quantity: i64,

    /// Number of resting orders at this price
    #[schema(example = 3)]
    pub order_count: i64,
}

#[derive(Debug, Clone, Serialize, Deserialize, ToSchema)]
pub struct OrderBookDepthResponse {
    pub symbol: String,
    pub bids: Vec<PriceLevel>,
    pub asks: Vec<PriceLevel>,
    pub timestamp: i64,
}

#[derive(Debug, Clone, Serialize, Deserialize, ToSchema)]
pub struct TradeHistoryResponse {
    pub symbol: String,
    pub trades: Vec<TradeResponse>,
}

#[derive(Debug, Clone, Serialize, Deserialize, ToSchema)]
pub struct CandlePoint {
    /// Timestamp of the start of the candle interval (UNIX seconds)
    #[schema(example = 1718150400)]
    pub time: i64,

    /// Opening price formatted as float (cents / 100.0)
    #[schema(example = 182.50)]
    pub open: f64,

    /// Highest price in interval formatted as float
    #[schema(example = 185.00)]
    pub high: f64,

    /// Lowest price in interval formatted as float
    #[schema(example = 181.20)]
    pub low: f64,

    /// Closing price formatted as float
    #[schema(example = 184.10)]
    pub close: f64,

    /// Total traded asset quantity during the interval
    #[schema(example = 1250000)]
    pub volume: i64,
}

#[derive(Debug, Clone, Deserialize, IntoParams)]
pub struct ChartQuery {
    /// Start timestamp in UNIX seconds
    pub start_ts: i64,

    /// End timestamp in UNIX seconds
    pub end_ts: i64,

    /// Interval duration, e.g. "1s", "5s", "15s", "1m", "5m", "15m", "1h", "1d" (defaults to "1m")
    pub interval: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize, ToSchema)]
pub struct HealthResponse {
    pub status: String,
    pub database: String,
    pub version: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, ToSchema)]
pub struct WsDepthPayload {
    /// Reference mid price in integer cents
    #[schema(example = 5000000)]
    pub mid_price: i64,
    /// Bids within bounds (sorted DESC)
    pub bids: Vec<PriceLevel>,
    /// Asks within bounds (sorted ASC)
    pub asks: Vec<PriceLevel>,
}

#[derive(Debug, Clone, Serialize, Deserialize, ToSchema)]
pub struct WsSnapshotPayload {
    /// Message type indicator, e.g. "snapshot"
    #[schema(example = "snapshot")]
    pub r#type: String,
    /// Traded pair symbol
    #[schema(example = "BTC-USD")]
    pub symbol: String,
    /// Server snapshot timestamp (UNIX milliseconds)
    #[schema(example = 1718150400000_i64)]
    pub timestamp: i64,
    /// Order book depth clipped to specified price bounds
    pub depth: WsDepthPayload,
    /// Recent executed trade history (up to 25 records)
    pub trades: Vec<TradeResponse>,
}

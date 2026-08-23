use super::dto::{
    CandlePoint, ChartQuery, HealthResponse, OrderBookDepthResponse, TradeHistoryResponse,
};
use super::service::MarketService;
use crate::error::{AppError, ErrorResponse};
use axum::{
    extract::{
        ws::{Message, WebSocket, WebSocketUpgrade},
        FromRef, Path, Query, State,
    },
    response::IntoResponse,
    routing::get,
    Json, Router,
};
use serde::Deserialize;
use std::sync::Arc;
use std::time::Duration;
use tokio::time::interval;

#[derive(Deserialize)]
pub struct TradesQuery {
    pub limit: Option<i64>,
}

#[utoipa::path(
    get,
    path = "/api/v1/orderbook/{symbol}",
    params(
        ("symbol" = String, Path, description = "Trading pair symbol, e.g. BTC-USD")
    ),
    responses(
        (status = 200, description = "Aggregated level-2 order book depth", body = OrderBookDepthResponse),
        (status = 500, description = "Internal server error", body = ErrorResponse)
    ),
    tag = "Market"
)]
pub async fn get_orderbook(
    State(service): State<Arc<MarketService>>,
    Path(symbol): Path<String>,
) -> Result<Json<OrderBookDepthResponse>, AppError> {
    let depth = service.get_orderbook_depth(&symbol).await?;
    Ok(Json(depth))
}

#[utoipa::path(
    get,
    path = "/api/v1/trades/{symbol}",
    params(
        ("symbol" = String, Path, description = "Trading pair symbol, e.g. BTC-USD")
    ),
    responses(
        (status = 200, description = "Recent executed trades", body = TradeHistoryResponse),
        (status = 500, description = "Internal server error", body = ErrorResponse)
    ),
    tag = "Market"
)]
pub async fn get_trades(
    State(service): State<Arc<MarketService>>,
    Path(symbol): Path<String>,
    Query(query): Query<TradesQuery>,
) -> Result<Json<TradeHistoryResponse>, AppError> {
    let trades = service.get_recent_trades(&symbol, query.limit).await?;
    Ok(Json(trades))
}

#[utoipa::path(
    get,
    path = "/api/v1/chart/{symbol}",
    params(
        ("symbol" = String, Path, description = "Trading pair symbol, e.g. BTC-USD"),
        ChartQuery
    ),
    responses(
        (status = 200, description = "Aggregated candlestick chart data", body = Vec<CandlePoint>),
        (status = 400, description = "Invalid timestamp range or interval", body = ErrorResponse),
        (status = 500, description = "Internal server error", body = ErrorResponse)
    ),
    tag = "Market"
)]
pub async fn get_chart(
    State(service): State<Arc<MarketService>>,
    Path(symbol): Path<String>,
    Query(query): Query<ChartQuery>,
) -> Result<Json<Vec<CandlePoint>>, AppError> {
    let candles = service
        .get_chart_data(
            &symbol,
            query.start_ts,
            query.end_ts,
            query.interval.as_deref(),
        )
        .await?;
    Ok(Json(candles))
}

#[utoipa::path(
    get,
    path = "/api/v1/health",
    responses(
        (status = 200, description = "Service health check", body = HealthResponse),
        (status = 500, description = "Database or internal error", body = ErrorResponse)
    ),
    tag = "System"
)]
pub async fn health_check(
    State(service): State<Arc<MarketService>>,
) -> Result<Json<HealthResponse>, AppError> {
    let health = service.get_health().await?;
    Ok(Json(health))
}

/// WebSocket Stream for real-time +-2% depth and recent 25 trades every 1s
pub async fn ws_market_stream(
    ws: WebSocketUpgrade,
    State(service): State<Arc<MarketService>>,
    Path(symbol): Path<String>,
) -> impl IntoResponse {
    ws.on_upgrade(move |socket| handle_ws_socket(socket, service, symbol))
}

async fn handle_ws_socket(mut socket: WebSocket, service: Arc<MarketService>, symbol: String) {
    let mut ticker = interval(Duration::from_millis(1000));

    loop {
        tokio::select! {
            _ = ticker.tick() => {
                if let Ok(snapshot) = service.get_bounded_depth_and_trades(&symbol, 0.02, 25).await {
                    if let Ok(json_str) = serde_json::to_string(&snapshot) {
                        if socket.send(Message::Text(json_str.into())).await.is_err() {
                            break;
                        }
                    }
                }
            }
            msg = socket.recv() => {
                match msg {
                    Some(Ok(Message::Close(_))) | None => break,
                    Some(Ok(Message::Ping(v))) => {
                        if socket.send(Message::Pong(v)).await.is_err() {
                            break;
                        }
                    }
                    _ => {}
                }
            }
        }
    }
}

pub fn router<S>() -> Router<S>
where
    Arc<MarketService>: FromRef<S>,
    S: Clone + Send + Sync + 'static,
{
    Router::new()
        .route("/orderbook/{symbol}", get(get_orderbook))
        .route("/trades/{symbol}", get(get_trades))
        .route("/chart/{symbol}", get(get_chart))
        .route("/health", get(health_check))
        .route("/ws/{symbol}", get(ws_market_stream))
}

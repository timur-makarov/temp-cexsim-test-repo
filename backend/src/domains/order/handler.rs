use super::dto::{
    CancelAllOrdersQuery, CancelAllOrdersResponse, CancelOrderResponse, ClosePositionRequest,
    ClosePositionResponse, ListOrdersQuery, ListPositionHistoryQuery, ListUserTradesQuery,
    OrderResponse, PlaceOrderRequest, PlaceOrderResponse, PositionHistoryResponse,
    PositionResponse, TradeResponse,
};
use super::service::OrderService;
use crate::domains::user::handler::AuthUser;
use crate::domains::user::service::UserService;
use crate::error::{AppError, ErrorResponse};
use axum::{
    extract::{
        ws::{Message, WebSocket, WebSocketUpgrade},
        FromRef, Path, Query, State,
    },
    http::StatusCode,
    response::IntoResponse,
    routing::{get, post},
    Json, Router,
};
use serde::Deserialize;
use std::sync::Arc;
use std::time::Duration;
use tokio::time::interval;

#[derive(Deserialize)]
pub struct WsAuthQuery {
    pub api_key: Option<String>,
}

#[utoipa::path(
    post,
    path = "/api/v1/orders",
    request_body = PlaceOrderRequest,
    responses(
        (status = 201, description = "Order placed successfully (matched or placed on book)", body = PlaceOrderResponse),
        (status = 400, description = "Invalid request payload", body = ErrorResponse),
        (status = 401, description = "Unauthorized - invalid or missing API key", body = ErrorResponse),
        (status = 500, description = "Internal server error", body = ErrorResponse)
    ),
    security(
        ("BearerAuth" = [])
    ),
    tag = "Orders"
)]
pub async fn place_order(
    auth: AuthUser,
    State(service): State<Arc<OrderService>>,
    Json(payload): Json<PlaceOrderRequest>,
) -> Result<(StatusCode, Json<PlaceOrderResponse>), AppError> {
    let result = service.place_order(&auth.0.id, payload).await?;
    Ok((StatusCode::CREATED, Json(result)))
}

#[utoipa::path(
    get,
    path = "/api/v1/orders",
    params(
        ListOrdersQuery
    ),
    responses(
        (status = 200, description = "List of user orders", body = Vec<OrderResponse>),
        (status = 401, description = "Unauthorized - invalid or missing API key", body = ErrorResponse),
        (status = 500, description = "Internal server error", body = ErrorResponse)
    ),
    security(
        ("BearerAuth" = [])
    ),
    tag = "Orders"
)]
pub async fn list_orders(
    auth: AuthUser,
    State(service): State<Arc<OrderService>>,
    Query(query): Query<ListOrdersQuery>,
) -> Result<Json<Vec<OrderResponse>>, AppError> {
    let orders = service
        .list_user_orders(
            &auth.0.id,
            query.status,
            query.symbol.as_deref(),
            query.limit,
        )
        .await?;
    Ok(Json(orders))
}

#[utoipa::path(
    delete,
    path = "/api/v1/orders",
    params(
        CancelAllOrdersQuery
    ),
    responses(
        (status = 200, description = "All open orders cancelled", body = CancelAllOrdersResponse),
        (status = 401, description = "Unauthorized - invalid or missing API key", body = ErrorResponse),
        (status = 500, description = "Internal server error", body = ErrorResponse)
    ),
    security(
        ("BearerAuth" = [])
    ),
    tag = "Orders"
)]
pub async fn cancel_all_orders(
    auth: AuthUser,
    State(service): State<Arc<OrderService>>,
    Query(query): Query<CancelAllOrdersQuery>,
) -> Result<Json<CancelAllOrdersResponse>, AppError> {
    let result = service
        .cancel_all_orders(&auth.0.id, query.symbol.as_deref())
        .await?;
    Ok(Json(result))
}

#[utoipa::path(
    get,
    path = "/api/v1/orders/{id}",
    params(
        ("id" = String, Path, description = "Unique order UUID")
    ),
    responses(
        (status = 200, description = "Order details retrieved", body = OrderResponse),
        (status = 401, description = "Unauthorized - invalid or missing API key", body = ErrorResponse),
        (status = 403, description = "Forbidden - cannot view another user's order", body = ErrorResponse),
        (status = 404, description = "Order not found", body = ErrorResponse),
        (status = 500, description = "Internal server error", body = ErrorResponse)
    ),
    security(
        ("BearerAuth" = [])
    ),
    tag = "Orders"
)]
pub async fn get_order(
    auth: AuthUser,
    State(service): State<Arc<OrderService>>,
    Path(id): Path<String>,
) -> Result<Json<OrderResponse>, AppError> {
    let order = service.get_order(&auth.0.id, &id).await?;
    Ok(Json(order))
}

#[utoipa::path(
    delete,
    path = "/api/v1/orders/{id}",
    params(
        ("id" = String, Path, description = "Unique order UUID")
    ),
    responses(
        (status = 200, description = "Order successfully cancelled", body = CancelOrderResponse),
        (status = 401, description = "Unauthorized - invalid or missing API key", body = ErrorResponse),
        (status = 403, description = "Forbidden - cannot cancel another user's order", body = ErrorResponse),
        (status = 404, description = "Order not found", body = ErrorResponse),
        (status = 409, description = "Order cannot be cancelled (already filled/cancelled)", body = ErrorResponse),
        (status = 500, description = "Internal server error", body = ErrorResponse)
    ),
    security(
        ("BearerAuth" = [])
    ),
    tag = "Orders"
)]
pub async fn cancel_order(
    auth: AuthUser,
    State(service): State<Arc<OrderService>>,
    Path(id): Path<String>,
) -> Result<Json<CancelOrderResponse>, AppError> {
    let result = service.cancel_order(&auth.0.id, &id).await?;
    Ok(Json(result))
}

#[utoipa::path(
    post,
    path = "/api/v1/positions/{symbol}/close",
    params(
        ("symbol" = String, Path, description = "Trading pair symbol to close, e.g. BTC-USD")
    ),
    responses(
        (status = 200, description = "Position closed successfully with offsetting market order", body = ClosePositionResponse),
        (status = 400, description = "No open position to close or invalid symbol", body = ErrorResponse),
        (status = 401, description = "Unauthorized - invalid or missing API key", body = ErrorResponse),
        (status = 500, description = "Internal server error", body = ErrorResponse)
    ),
    security(
        ("BearerAuth" = [])
    ),
    tag = "Positions"
)]
pub async fn close_position(
    auth: AuthUser,
    State(service): State<Arc<OrderService>>,
    Path(symbol): Path<String>,
) -> Result<Json<ClosePositionResponse>, AppError> {
    let result = service.close_position(&auth.0.id, &symbol).await?;
    Ok(Json(result))
}

#[utoipa::path(
    post,
    path = "/api/v1/positions/close",
    request_body = ClosePositionRequest,
    responses(
        (status = 200, description = "Position closed successfully with offsetting market order", body = ClosePositionResponse),
        (status = 400, description = "No open position to close or invalid symbol", body = ErrorResponse),
        (status = 401, description = "Unauthorized - invalid or missing API key", body = ErrorResponse),
        (status = 500, description = "Internal server error", body = ErrorResponse)
    ),
    security(
        ("BearerAuth" = [])
    ),
    tag = "Positions"
)]
pub async fn close_position_body(
    auth: AuthUser,
    State(service): State<Arc<OrderService>>,
    Json(req): Json<ClosePositionRequest>,
) -> Result<Json<ClosePositionResponse>, AppError> {
    let result = service.close_position(&auth.0.id, &req.symbol).await?;
    Ok(Json(result))
}

#[utoipa::path(
    get,
    path = "/api/v1/users/me/positions",
    responses(
        (status = 200, description = "User active positions", body = Vec<PositionResponse>),
        (status = 401, description = "Unauthorized - invalid or missing API key", body = ErrorResponse),
        (status = 500, description = "Internal server error", body = ErrorResponse)
    ),
    security(
        ("BearerAuth" = [])
    ),
    tag = "Positions"
)]
pub async fn get_user_positions(
    auth: AuthUser,
    State(service): State<Arc<OrderService>>,
) -> Result<Json<Vec<PositionResponse>>, AppError> {
    let positions = service.get_user_positions(&auth.0.id).await?;
    Ok(Json(positions))
}

#[utoipa::path(
    get,
    path = "/api/v1/users/me/position-history",
    params(
        ListPositionHistoryQuery
    ),
    responses(
        (status = 200, description = "User closed position history", body = Vec<PositionHistoryResponse>),
        (status = 401, description = "Unauthorized - invalid or missing API key", body = ErrorResponse),
        (status = 500, description = "Internal server error", body = ErrorResponse)
    ),
    security(
        ("BearerAuth" = [])
    ),
    tag = "Positions"
)]
pub async fn get_user_position_history(
    auth: AuthUser,
    State(service): State<Arc<OrderService>>,
    Query(query): Query<ListPositionHistoryQuery>,
) -> Result<Json<Vec<PositionHistoryResponse>>, AppError> {
    let history = service
        .get_user_position_history(&auth.0.id, query.symbol.as_deref(), query.limit)
        .await?;
    Ok(Json(history))
}

#[utoipa::path(
    get,
    path = "/api/v1/users/me/trades",
    params(
        ListUserTradesQuery
    ),
    responses(
        (status = 200, description = "List of user executed trades", body = Vec<TradeResponse>),
        (status = 401, description = "Unauthorized - invalid or missing API key", body = ErrorResponse),
        (status = 500, description = "Internal server error", body = ErrorResponse)
    ),
    security(
        ("BearerAuth" = [])
    ),
    tag = "Users"
)]
pub async fn list_user_trades(
    auth: AuthUser,
    State(service): State<Arc<OrderService>>,
    Query(query): Query<ListUserTradesQuery>,
) -> Result<Json<Vec<TradeResponse>>, AppError> {
    let trades = service
        .list_user_trades(&auth.0.id, query.symbol.as_deref(), query.limit)
        .await?;
    Ok(Json(trades))
}

/// Helper to resolve actor identifier for WebSocket user stream
async fn resolve_ws_actor_id(
    user_service: &UserService,
    identifier: &str,
) -> Result<String, StatusCode> {
    let clean = identifier.trim();
    if clean.is_empty() {
        return Err(StatusCode::UNAUTHORIZED);
    }

    if clean.starts_with("bot:") || clean.starts_with("bot_") {
        Ok(clean.to_string())
    } else if clean.starts_with("0x") || clean.starts_with("0X") {
        Ok(clean.to_lowercase())
    } else {
        match user_service.get_user_by_id_or_address(clean).await {
            Ok(u) => Ok(u.id),
            Err(_) => Err(StatusCode::UNAUTHORIZED),
        }
    }
}

/// WebSocket user stream by API key, address, or bot id in path
pub async fn ws_user_stream_path(
    ws: WebSocketUpgrade,
    State(order_service): State<Arc<OrderService>>,
    State(user_service): State<Arc<UserService>>,
    Path(identifier): Path<String>,
) -> impl IntoResponse {
    let actor_id = match resolve_ws_actor_id(&user_service, &identifier).await {
        Ok(id) => id,
        Err(status) => return status.into_response(),
    };

    ws.on_upgrade(move |socket| handle_user_ws_socket(socket, order_service, actor_id))
}

/// WebSocket user stream by API key, address, or bot id in query params
pub async fn ws_user_stream_query(
    ws: WebSocketUpgrade,
    State(order_service): State<Arc<OrderService>>,
    State(user_service): State<Arc<UserService>>,
    Query(auth_query): Query<WsAuthQuery>,
) -> impl IntoResponse {
    let identifier = match auth_query.api_key {
        Some(k) if !k.trim().is_empty() => k,
        _ => return StatusCode::UNAUTHORIZED.into_response(),
    };

    let actor_id = match resolve_ws_actor_id(&user_service, &identifier).await {
        Ok(id) => id,
        Err(status) => return status.into_response(),
    };

    ws.on_upgrade(move |socket| handle_user_ws_socket(socket, order_service, actor_id))
}

async fn handle_user_ws_socket(mut socket: WebSocket, service: Arc<OrderService>, user_id: String) {
    let mut ticker = interval(Duration::from_millis(1000));

    loop {
        tokio::select! {
            _ = ticker.tick() => {
                if let Ok(snapshot) = service.get_user_snapshot(&user_id).await {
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
    Arc<OrderService>: FromRef<S>,
    Arc<UserService>: FromRef<S>,
    S: Clone + Send + Sync + 'static,
{
    Router::new()
        .route(
            "/orders",
            post(place_order).get(list_orders).delete(cancel_all_orders),
        )
        .route("/orders/{id}", get(get_order).delete(cancel_order))
        .route("/users/me/trades", get(list_user_trades))
        .route("/users/me/positions", get(get_user_positions))
        .route("/users/me/position-history", get(get_user_position_history))
        .route("/positions/{symbol}/close", post(close_position))
        .route("/positions/close", post(close_position_body))
        .route("/ws/user/{api_key}", get(ws_user_stream_path))
        .route("/ws/user", get(ws_user_stream_query))
}

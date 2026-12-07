use axum::{
    extract::{Path, State},
    http::StatusCode,
    response::IntoResponse,
    routing::{get, post},
    Json, Router,
};
use std::sync::Arc;
use uuid::Uuid;

use super::dto::{
    CreateMarketGroupRequest, CreatePredictionMarketRequest, DeployAccountRequest, FaucetRequest,
    PlacePredictionOrderRequest, RedeemPositionsRequest, ResolveGroupMarketRequest,
    ResolveMarketRequest,
};
use super::operator_auth::OperatorAuth;
use super::service::PredictionMarketService;
use crate::error::AppError;

pub fn prediction_market_routes(service: Arc<PredictionMarketService>) -> Router {
    Router::new()
        .route(
            "/api/v1/prediction-markets",
            post(create_market).get(list_markets),
        )
        .route("/api/v1/prediction-markets/{id}", get(get_market))
        .route(
            "/api/v1/prediction-markets/groups",
            post(create_market_group).get(list_market_groups),
        )
        .route(
            "/api/v1/prediction-markets/groups/{id}/resolve",
            post(resolve_market_group),
        )
        .route("/api/v1/prediction-markets/orders", post(place_order))
        .route(
            "/api/v1/prediction-markets/orders/{id}/cancel",
            post(cancel_order),
        )
        .route(
            "/api/v1/prediction-markets/users/{address}/orders",
            get(list_user_orders),
        )
        .route(
            "/api/v1/prediction-markets/users/{address}/trades",
            get(list_user_trades),
        )
        .route(
            "/api/v1/prediction-markets/users/{address}/balances",
            get(get_user_balances),
        )
        .route(
            "/api/v1/prediction-markets/{id}/orderbook",
            get(get_orderbook),
        )
        .route(
            "/api/v1/prediction-markets/{id}/resolve",
            post(resolve_market),
        )
        .route(
            "/api/v1/prediction-markets/positions/redeem",
            post(redeem_positions),
        )
        .route("/api/v1/prediction-markets/faucet", post(request_faucet))
        .route(
            "/api/v1/prediction-markets/account/deploy",
            post(deploy_account),
        )
        .route(
            "/api/v1/prediction-markets/addresses",
            get(get_contract_addresses),
        )
        .with_state(service)
}

async fn deploy_account(
    State(service): State<Arc<PredictionMarketService>>,
    Json(req): Json<DeployAccountRequest>,
) -> Result<impl IntoResponse, AppError> {
    let res = service.deploy_user_account(&req.owner).await?;
    Ok((StatusCode::OK, Json(res)))
}

async fn create_market(
    State(service): State<Arc<PredictionMarketService>>,
    Json(req): Json<CreatePredictionMarketRequest>,
) -> Result<impl IntoResponse, AppError> {
    let res = service.create_market(req).await?;
    Ok((StatusCode::CREATED, Json(res)))
}

async fn list_markets(
    State(service): State<Arc<PredictionMarketService>>,
) -> Result<impl IntoResponse, AppError> {
    let res = service.list_markets().await?;
    Ok((StatusCode::OK, Json(res)))
}

async fn get_market(
    State(service): State<Arc<PredictionMarketService>>,
    Path(id): Path<Uuid>,
) -> Result<impl IntoResponse, AppError> {
    let res = service.get_market(&id).await?;
    Ok((StatusCode::OK, Json(res)))
}

async fn create_market_group(
    State(service): State<Arc<PredictionMarketService>>,
    Json(req): Json<CreateMarketGroupRequest>,
) -> Result<impl IntoResponse, AppError> {
    let res = service.create_market_group(req).await?;
    Ok((StatusCode::CREATED, Json(res)))
}

async fn list_market_groups(
    State(service): State<Arc<PredictionMarketService>>,
) -> Result<impl IntoResponse, AppError> {
    let res = service.list_market_groups().await?;
    Ok((StatusCode::OK, Json(res)))
}

/// Resolve a market group. Requires the header `X-Operator-Key` (equal to `OPERATOR_API_KEY`):
/// 401 when it is missing or wrong, 403 when the server has no `OPERATOR_API_KEY`.
async fn resolve_market_group(
    _auth: OperatorAuth,
    State(service): State<Arc<PredictionMarketService>>,
    Path(id): Path<Uuid>,
    Json(req): Json<ResolveGroupMarketRequest>,
) -> Result<impl IntoResponse, AppError> {
    service
        .resolve_market_group(&id, &req.winning_candidate_id)
        .await?;
    Ok((
        StatusCode::OK,
        Json(serde_json::json!({ "status": "RESOLVED" })),
    ))
}

async fn place_order(
    State(service): State<Arc<PredictionMarketService>>,
    Json(req): Json<PlacePredictionOrderRequest>,
) -> Result<impl IntoResponse, AppError> {
    let res = service.place_order(req).await?;
    Ok((StatusCode::CREATED, Json(res)))
}

async fn get_orderbook(
    State(service): State<Arc<PredictionMarketService>>,
    Path(token_id): Path<String>,
) -> Result<impl IntoResponse, AppError> {
    let res = service.get_orderbook_depth(&token_id);
    Ok((StatusCode::OK, Json(res)))
}

/// Resolve a market. Requires the header `X-Operator-Key` (equal to `OPERATOR_API_KEY`):
/// 401 when it is missing or wrong, 403 when the server has no `OPERATOR_API_KEY`.
async fn resolve_market(
    _auth: OperatorAuth,
    State(service): State<Arc<PredictionMarketService>>,
    Path(id): Path<Uuid>,
    Json(req): Json<ResolveMarketRequest>,
) -> Result<impl IntoResponse, AppError> {
    service.resolve_market(&id, req).await?;
    Ok((
        StatusCode::OK,
        Json(serde_json::json!({ "status": "RESOLVED" })),
    ))
}

async fn get_user_balances(
    State(service): State<Arc<PredictionMarketService>>,
    Path(address): Path<String>,
) -> Result<impl IntoResponse, AppError> {
    let res = service.get_user_balances(&address).await?;
    Ok((StatusCode::OK, Json(res)))
}

async fn redeem_positions(
    State(service): State<Arc<PredictionMarketService>>,
    Json(req): Json<RedeemPositionsRequest>,
) -> Result<impl IntoResponse, AppError> {
    let res = service.redeem_positions(req).await?;
    Ok((StatusCode::OK, Json(res)))
}

async fn request_faucet(
    State(service): State<Arc<PredictionMarketService>>,
    Json(req): Json<FaucetRequest>,
) -> Result<impl IntoResponse, AppError> {
    let res = service.request_faucet(req).await?;
    Ok((StatusCode::OK, Json(res)))
}

async fn list_user_orders(
    State(service): State<Arc<PredictionMarketService>>,
    Path(address): Path<String>,
) -> Result<impl IntoResponse, AppError> {
    let res = service.list_user_orders(&address, None).await?;
    Ok((StatusCode::OK, Json(res)))
}

async fn list_user_trades(
    State(service): State<Arc<PredictionMarketService>>,
    Path(address): Path<String>,
) -> Result<impl IntoResponse, AppError> {
    let res = service.list_user_trades(&address, None).await?;
    Ok((StatusCode::OK, Json(res)))
}

async fn cancel_order(
    State(service): State<Arc<PredictionMarketService>>,
    Path(id): Path<Uuid>,
) -> Result<impl IntoResponse, AppError> {
    service.cancel_order(&id).await?;
    Ok((
        StatusCode::OK,
        Json(serde_json::json!({ "status": "CANCELLED" })),
    ))
}

async fn get_contract_addresses() -> impl IntoResponse {
    match crate::config::ContractAddresses::load_dynamic() {
        Some(addr) => (
            StatusCode::OK,
            Json(serde_json::to_value(addr).unwrap_or_default()),
        ),
        None => (
            StatusCode::SERVICE_UNAVAILABLE,
            Json(serde_json::json!({
                "error": "Contract addresses not available. Ensure contract-deployer has finished execution."
            })),
        ),
    }
}

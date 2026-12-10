pub mod config;
pub mod domains;
pub mod error;
pub mod openapi;
pub mod platform;

use axum::extract::FromRef;
use axum::Router;
use std::sync::Arc;
use tower_http::cors::CorsLayer;
use tower_http::services::{ServeDir, ServeFile};
use tower_http::trace::TraceLayer;
use utoipa::OpenApi;
use utoipa_swagger_ui::SwaggerUi;

use crate::domains::market::repo::MarketRepository;
use crate::domains::market::service::MarketService;
use crate::domains::order::repo::OrderRepository;
use crate::domains::order::service::OrderService;
use crate::domains::prediction_market::{
    prediction_market_routes, ChainSettings, PredictionMarketRepo, PredictionMarketService,
    PredictionOrderBookEngine, SettlementQueue, SettlementWorker,
};
use crate::domains::user::repo::UserRepository;
use crate::domains::user::service::UserService;
use crate::openapi::ApiDoc;
use crate::platform::database::DbPool;

#[derive(Clone)]
pub struct AppState {
    pub user_service: Arc<UserService>,
    pub order_service: Arc<OrderService>,
    pub market_service: Arc<MarketService>,
    pub prediction_market_service: Arc<PredictionMarketService>,
}

impl FromRef<AppState> for Arc<UserService> {
    fn from_ref(state: &AppState) -> Self {
        state.user_service.clone()
    }
}

impl FromRef<AppState> for Arc<OrderService> {
    fn from_ref(state: &AppState) -> Self {
        state.order_service.clone()
    }
}

impl FromRef<AppState> for Arc<MarketService> {
    fn from_ref(state: &AppState) -> Self {
        state.market_service.clone()
    }
}

impl FromRef<AppState> for Arc<PredictionMarketService> {
    fn from_ref(state: &AppState) -> Self {
        state.prediction_market_service.clone()
    }
}

pub fn create_app(pool: DbPool) -> Router {
    let config = config::Config::from_env();
    let user_repo = Arc::new(UserRepository::new(pool.clone()));
    let user_service = Arc::new(UserService::new(user_repo));

    let order_repo = Arc::new(OrderRepository::new(pool.clone()));
    let order_service = Arc::new(OrderService::new(order_repo));

    let market_repo = Arc::new(MarketRepository::new(pool.clone()));
    let market_service = Arc::new(MarketService::new(market_repo));

    // Initialize Prediction Market domain
    let pm_repo = PredictionMarketRepo::new(pool.clone());
    let pm_repo_init = pm_repo.clone();
    tokio::spawn(async move {
        let _ = pm_repo_init.init_tables().await;
    });

    let exchange_address = config.ctf_exchange_address.clone();
    let rpc_url = config.polygon_rpc_url.clone();
    let operator_private_key = config.operator_private_key.clone();
    let chain_id = config.polygon_chain_id;
    let makar_coin_address = config.makar_coin_address.clone();

    let blockchain_client = crate::domains::prediction_market::BlockchainClient::new(
        rpc_url,
        exchange_address.clone(),
        makar_coin_address,
        operator_private_key,
        chain_id,
    );

    let conditional_tokens_address = config.conditional_tokens_address.clone();

    let (settlement_tx, settlement_rx) = tokio::sync::mpsc::channel(1000);
    SettlementWorker::spawn(settlement_rx, pm_repo.clone(), blockchain_client.clone());
    let settlement_queue = SettlementQueue::new(settlement_tx);
    let pm_orderbook = Arc::new(PredictionOrderBookEngine::new());
    let test_oracle_address = config.test_oracle_address.clone();
    let account_factory_address = config.account_factory_address.clone();

    let prediction_market_service = Arc::new(PredictionMarketService::new(
        pm_repo,
        pm_orderbook,
        settlement_queue,
        blockchain_client,
        ChainSettings {
            verifying_contract: exchange_address,
            ctf_address: conditional_tokens_address,
            test_oracle_address,
            account_factory_address,
            chain_id,
        },
    ));

    let pm_service_init = prediction_market_service.clone();
    tokio::spawn(async move {
        let _ = pm_service_init.load_market_links().await;
    });

    let state = AppState {
        user_service,
        order_service,
        market_service,
        prediction_market_service: prediction_market_service.clone(),
    };

    let api_router = Router::new()
        .merge(domains::user::handler::router())
        .merge(domains::order::handler::router())
        .merge(domains::market::handler::router())
        .with_state(state);

    let frontend_dir = if std::path::Path::new("frontend/dist").exists() {
        "frontend/dist"
    } else if std::path::Path::new("market/frontend/dist").exists() {
        "market/frontend/dist"
    } else {
        "frontend/dist"
    };

    let static_service = ServeDir::new(frontend_dir)
        .fallback(ServeFile::new(format!("{}/index.html", frontend_dir)));

    Router::new()
        .merge(SwaggerUi::new("/swagger-ui").url("/api-docs/openapi.json", ApiDoc::openapi()))
        .merge(prediction_market_routes(prediction_market_service))
        .nest("/api/v1", api_router)
        .fallback_service(static_service)
        .layer(TraceLayer::new_for_http())
        .layer(CorsLayer::permissive())
}

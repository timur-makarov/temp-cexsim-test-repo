use chrono::{DateTime, Utc};
use serde::{Deserialize, Serialize};
use uuid::Uuid;

use super::model::{MarketGroupCandidate, MarketStatus, OrderSide, Outcome, PredictionMarket};

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CreatePredictionMarketRequest {
    pub title: String,
    pub category: String,
    pub description: String,
    #[serde(default)]
    pub oracle_address: String,
    #[serde(default)]
    pub question_id: String,
    #[serde(default)]
    pub condition_id: String,
    #[serde(default)]
    pub yes_token_id: String,
    #[serde(default)]
    pub no_token_id: String,
    pub end_date: DateTime<Utc>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CreateMarketGroupCandidateInput {
    pub name: String,
    #[serde(default)]
    pub question_id: String,
    #[serde(default)]
    pub condition_id: String,
    #[serde(default)]
    pub yes_token_id: String,
    #[serde(default)]
    pub no_token_id: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CreateMarketGroupRequest {
    #[serde(default)]
    pub market_id: String,
    pub title: String,
    pub category: String,
    pub description: String,
    pub candidates: Vec<CreateMarketGroupCandidateInput>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct PredictionMarketResponse {
    pub id: Uuid,
    pub slug: String,
    pub title: String,
    pub category: String,
    pub description: String,
    pub oracle_address: String,
    pub question_id: String,
    pub condition_id: String,
    pub yes_token_id: String,
    pub no_token_id: String,
    pub end_date: DateTime<Utc>,
    pub status: MarketStatus,
    pub resolved_outcome: Option<Outcome>,
    pub created_at: DateTime<Utc>,
}

impl From<PredictionMarket> for PredictionMarketResponse {
    fn from(m: PredictionMarket) -> Self {
        Self {
            id: m.id,
            slug: m.slug,
            title: m.title,
            category: m.category,
            description: m.description,
            oracle_address: m.oracle_address,
            question_id: m.question_id,
            condition_id: m.condition_id,
            yes_token_id: m.yes_token_id,
            no_token_id: m.no_token_id,
            end_date: m.end_date,
            status: m.status,
            resolved_outcome: m.resolved_outcome,
            created_at: m.created_at,
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct MarketGroupCandidateResponse {
    pub id: Uuid,
    pub name: String,
    pub question_id: String,
    pub condition_id: String,
    pub yes_token_id: String,
    pub no_token_id: String,
}

impl From<MarketGroupCandidate> for MarketGroupCandidateResponse {
    fn from(c: MarketGroupCandidate) -> Self {
        Self {
            id: c.id,
            name: c.name,
            question_id: c.question_id,
            condition_id: c.condition_id,
            yes_token_id: c.yes_token_id,
            no_token_id: c.no_token_id,
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct MarketGroupResponse {
    pub id: Uuid,
    pub market_id: String,
    pub title: String,
    pub category: String,
    pub description: String,
    pub status: MarketStatus,
    pub resolved_candidate_id: Option<Uuid>,
    pub candidates: Vec<MarketGroupCandidateResponse>,
    pub created_at: DateTime<Utc>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct EIP712OrderPayload {
    pub maker: String,
    pub taker: String,
    pub token_id: String,
    pub maker_amount: String,
    pub taker_amount: String,
    pub side: OrderSide,
    pub fee_rate_bps: i64,
    pub nonce: i64,
    pub expiration: i64,
    pub signature: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct PlacePredictionOrderRequest {
    pub market_id: Uuid,
    pub price_bps: i64, // 1 - 99 cents
    pub quantity: i64,  // shares
    pub order: EIP712OrderPayload,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ResolveMarketRequest {
    pub outcome: Outcome, // YES, NO, VOID
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ResolveGroupMarketRequest {
    pub winning_candidate_id: Uuid,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct OrderBookLevel {
    pub price_bps: i64,
    pub quantity: i64,
    pub total: i64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct PredictionOrderBookDepth {
    pub token_id: String,
    pub bids: Vec<OrderBookLevel>,
    pub asks: Vec<OrderBookLevel>,
    pub mid_price_bps: Option<i64>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct FaucetRequest {
    pub recipient: String,
    pub amount: Option<u64>,
    /// EIP-712 signature over `FaucetRequest(address recipient,uint256 amount,uint256 deadline)`
    /// by the recipient's key (or by the owner key of the recipient's SimpleAccount).
    #[serde(default)]
    pub signature: Option<String>,
    /// Unix seconds; must be in the future and at most 10 minutes ahead.
    #[serde(default)]
    pub deadline: Option<u64>,
}

/// Body of `POST /api/v1/prediction-markets/orders/{id}/cancel`.
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct CancelPredictionOrderRequest {
    /// EIP-712 signature over `CancelOrder(string orderId,uint256 deadline)` by the key that
    /// signed the order.
    #[serde(default)]
    pub signature: Option<String>,
    /// Unix seconds; must be in the future and at most 10 minutes ahead.
    #[serde(default)]
    pub deadline: Option<u64>,
}

/// What a faucet request came to.
#[derive(Debug, Clone)]
pub enum FaucetOutcome {
    Minted(FaucetResponse),
    /// The recipient already got a mint within the last minute.
    RateLimited {
        retry_after_secs: u64,
    },
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct FaucetResponse {
    pub tx_hash: String,
    pub recipient: String,
    pub amount: u64,
    pub message: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct UserBalancesResponse {
    pub address: String,
    pub collateral_balance: f64,
    pub outcome_balances: std::collections::HashMap<String, f64>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct RedeemPositionsRequest {
    pub condition_id: String,
    pub user_address: String,
    pub index_sets: Option<Vec<u64>>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct RedeemPositionsResponse {
    pub tx_hash: String,
    pub condition_id: String,
    pub message: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct DeployAccountRequest {
    pub owner: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct DeployAccountResponse {
    pub tx_hash: String,
    pub account: String,
    pub message: String,
}

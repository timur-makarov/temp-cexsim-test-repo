use chrono::{DateTime, Utc};
use serde::{Deserialize, Serialize};
use uuid::Uuid;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum MarketStatus {
    Open,
    Resolved,
    Void,
}

impl std::fmt::Display for MarketStatus {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            MarketStatus::Open => write!(f, "OPEN"),
            MarketStatus::Resolved => write!(f, "RESOLVED"),
            MarketStatus::Void => write!(f, "VOID"),
        }
    }
}

impl From<String> for MarketStatus {
    fn from(s: String) -> Self {
        match s.to_uppercase().as_str() {
            "RESOLVED" => MarketStatus::Resolved,
            "VOID" => MarketStatus::Void,
            _ => MarketStatus::Open,
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum Outcome {
    Yes,
    No,
    Void,
}

impl std::fmt::Display for Outcome {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Outcome::Yes => write!(f, "YES"),
            Outcome::No => write!(f, "NO"),
            Outcome::Void => write!(f, "VOID"),
        }
    }
}

impl From<String> for Outcome {
    fn from(s: String) -> Self {
        match s.to_uppercase().as_str() {
            "NO" => Outcome::No,
            "VOID" => Outcome::Void,
            _ => Outcome::Yes,
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum OrderSide {
    Buy,
    Sell,
}

impl std::fmt::Display for OrderSide {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            OrderSide::Buy => write!(f, "BUY"),
            OrderSide::Sell => write!(f, "SELL"),
        }
    }
}

impl From<String> for OrderSide {
    fn from(s: String) -> Self {
        match s.to_uppercase().as_str() {
            "SELL" => OrderSide::Sell,
            _ => OrderSide::Buy,
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum OrderStatus {
    Open,
    PartiallyFilled,
    Filled,
    Cancelled,
}

impl std::fmt::Display for OrderStatus {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            OrderStatus::Open => write!(f, "OPEN"),
            OrderStatus::PartiallyFilled => write!(f, "PARTIALLY_FILLED"),
            OrderStatus::Filled => write!(f, "FILLED"),
            OrderStatus::Cancelled => write!(f, "CANCELLED"),
        }
    }
}

impl From<String> for OrderStatus {
    fn from(s: String) -> Self {
        match s.to_uppercase().as_str() {
            "PARTIALLY_FILLED" => OrderStatus::PartiallyFilled,
            "FILLED" => OrderStatus::Filled,
            "CANCELLED" => OrderStatus::Cancelled,
            _ => OrderStatus::Open,
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct PredictionMarket {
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

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct MarketGroup {
    pub id: Uuid,
    pub market_id: String,
    pub title: String,
    pub category: String,
    pub description: String,
    pub status: MarketStatus,
    pub resolved_candidate_id: Option<Uuid>,
    pub created_at: DateTime<Utc>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct MarketGroupCandidate {
    pub id: Uuid,
    pub market_group_id: Uuid,
    pub name: String,
    pub question_id: String,
    pub condition_id: String,
    pub yes_token_id: String,
    pub no_token_id: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct SignedOrder {
    pub id: Uuid,
    pub market_id: Uuid,
    pub token_id: String,
    pub maker: String,
    pub taker: String,
    pub maker_amount: String,
    pub taker_amount: String,
    pub side: OrderSide,
    pub price_bps: i64,
    pub quantity: i64,
    pub filled_quantity: i64,
    pub fee_rate_bps: i64,
    pub nonce: i64,
    pub expiration: i64,
    pub signature: String,
    pub status: OrderStatus,
    pub created_at: DateTime<Utc>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct PredictionTrade {
    pub id: Uuid,
    pub market_id: Uuid,
    pub token_id: String,
    pub buyer: String,
    pub seller: String,
    pub price_bps: i64,
    pub quantity: i64,
    pub collateral_amount: i64,
    pub tx_hash: Option<String>,
    pub created_at: DateTime<Utc>,
}

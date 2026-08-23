use serde::{Deserialize, Serialize};
use std::env;

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct ContractAddresses {
    #[serde(rename = "chainId")]
    pub chain_id: u64,
    #[serde(rename = "makarCoin")]
    pub makar_coin: String,
    #[serde(rename = "conditionalTokens")]
    pub conditional_tokens: String,
    #[serde(rename = "negRiskAdapter")]
    pub neg_risk_adapter: String,
    #[serde(rename = "testOracle")]
    pub test_oracle: String,
    #[serde(rename = "ctfExchange")]
    pub ctf_exchange: String,
    #[serde(rename = "entryPoint")]
    pub entry_point: String,
    #[serde(rename = "accountFactory")]
    pub account_factory: String,
    #[serde(rename = "paymaster")]
    pub paymaster: String,
}

impl ContractAddresses {
    pub fn load_dynamic() -> Option<Self> {
        let candidates = [
            "/data/addresses.json",
            "contracts/addresses.json",
            "../contracts/addresses.json",
        ];

        for path in candidates {
            if let Ok(content) = std::fs::read_to_string(path) {
                if let Ok(addr) = serde_json::from_str::<Self>(&content) {
                    tracing::info!("Loaded dynamic contract addresses from {}", path);
                    return Some(addr);
                }
            }
        }
        None
    }
}

#[derive(Clone, Debug)]
pub struct Config {
    pub host: String,
    pub port: u16,
    pub database_url: String,
    pub polygon_rpc_url: String,
    pub polygon_chain_id: u64,
    pub operator_private_key: String,
    pub ctf_exchange_address: String,
    pub makar_coin_address: String,
    pub test_oracle_address: String,
    pub conditional_tokens_address: String,
    pub account_factory_address: String,
}

impl Config {
    pub fn from_env() -> Self {
        let dynamic_addr = ContractAddresses::load_dynamic();

        let host = env::var("HOST").unwrap_or_else(|_| "127.0.0.1".to_string());
        let port = env::var("PORT")
            .ok()
            .and_then(|p| p.parse().ok())
            .unwrap_or(8080);
        let database_url =
            env::var("DATABASE_URL").unwrap_or_else(|_| "sqlite://market.db?mode=rwc".to_string());

        let polygon_rpc_url =
            env::var("POLYGON_RPC_URL").unwrap_or_else(|_| "http://localhost:8545".to_string());
        let polygon_chain_id: u64 = dynamic_addr
            .as_ref()
            .map(|a| a.chain_id)
            .or_else(|| {
                env::var("POLYGON_CHAIN_ID")
                    .ok()
                    .and_then(|c| c.parse().ok())
            })
            .unwrap_or(31337);
        let operator_private_key = env::var("OPERATOR_PRIVATE_KEY").unwrap_or_else(|_| {
            "0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80".to_string()
        });
        let ctf_exchange_address = dynamic_addr
            .as_ref()
            .map(|a| a.ctf_exchange.clone())
            .or_else(|| env::var("CTF_EXCHANGE_ADDRESS").ok())
            .unwrap_or_default();
        let makar_coin_address = dynamic_addr
            .as_ref()
            .map(|a| a.makar_coin.clone())
            .or_else(|| env::var("MAKAR_COIN_ADDRESS").ok())
            .unwrap_or_default();
        let test_oracle_address = dynamic_addr
            .as_ref()
            .map(|a| a.test_oracle.clone())
            .or_else(|| env::var("TEST_ORACLE_ADDRESS").ok())
            .unwrap_or_default();
        let conditional_tokens_address = dynamic_addr
            .as_ref()
            .map(|a| a.conditional_tokens.clone())
            .or_else(|| env::var("CONDITIONAL_TOKENS_ADDRESS").ok())
            .unwrap_or_default();
        let account_factory_address = dynamic_addr
            .as_ref()
            .map(|a| a.account_factory.clone())
            .or_else(|| env::var("ACCOUNT_FACTORY_ADDRESS").ok())
            .unwrap_or_default();

        Self {
            host,
            port,
            database_url,
            polygon_rpc_url,
            polygon_chain_id,
            operator_private_key,
            ctf_exchange_address,
            makar_coin_address,
            test_oracle_address,
            conditional_tokens_address,
            account_factory_address,
        }
    }
}

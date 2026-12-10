use chrono::Utc;
use parking_lot::Mutex;
use std::collections::HashMap;
use std::sync::Arc;
use std::time::{Duration, Instant};
use tracing::info;
use uuid::Uuid;

use super::blockchain::BlockchainClient;
use super::dto::{
    CancelPredictionOrderRequest, CreateMarketGroupRequest, CreatePredictionMarketRequest,
    DeployAccountResponse, EIP712OrderPayload, FaucetOutcome, FaucetRequest, FaucetResponse,
    MarketGroupResponse, PlacePredictionOrderRequest, PredictionMarketResponse,
    PredictionOrderBookDepth, RedeemPositionsRequest, RedeemPositionsResponse,
    ResolveMarketRequest, UserBalancesResponse,
};
use super::eip712::{
    auth_deadline_is_valid, bytes32_to_hex, derive_collection_id, derive_condition_id,
    derive_position_id, parse_address, parse_bytes32, recover_cancel_order_signer,
    recover_faucet_request_signer, recover_order_signer, verify_order_signature,
};
use super::model::{
    MarketGroup, MarketGroupCandidate, MarketStatus, OrderSide, OrderStatus, Outcome,
    PredictionMarket, SignedOrder,
};
use super::orderbook::PredictionOrderBookEngine;
use super::repo::PredictionMarketRepo;
use super::settlement::SettlementQueue;
use crate::error::AppError;

#[derive(Clone)]
pub struct PredictionMarketService {
    repo: PredictionMarketRepo,
    orderbook: Arc<PredictionOrderBookEngine>,
    settlement: SettlementQueue,
    blockchain: BlockchainClient,
    verifying_contract: String,
    ctf_address: String,
    test_oracle_address: String,
    account_factory_address: String,
    chain_id: u64,
    /// Last faucet mint per recipient (lowercase address), for the one-per-minute rule.
    faucet_last_mint: Arc<Mutex<HashMap<String, Instant>>>,
}

/// A recipient gets at most one faucet mint in this window.
const FAUCET_COOLDOWN: Duration = Duration::from_mins(1);

fn unix_now() -> u64 {
    u64::try_from(Utc::now().timestamp()).unwrap_or(0)
}

/// The on-chain addresses and chain id the service works against.
pub struct ChainSettings {
    pub verifying_contract: String,
    pub ctf_address: String,
    pub test_oracle_address: String,
    pub account_factory_address: String,
    pub chain_id: u64,
}

impl PredictionMarketService {
    pub fn new(
        repo: PredictionMarketRepo,
        orderbook: Arc<PredictionOrderBookEngine>,
        settlement: SettlementQueue,
        blockchain: BlockchainClient,
        chain: ChainSettings,
    ) -> Self {
        let ChainSettings {
            verifying_contract,
            ctf_address,
            test_oracle_address,
            account_factory_address,
            chain_id,
        } = chain;
        Self {
            repo,
            orderbook,
            settlement,
            blockchain,
            verifying_contract,
            ctf_address,
            test_oracle_address,
            account_factory_address,
            chain_id,
            faucet_last_mint: Arc::new(Mutex::new(HashMap::new())),
        }
    }

    pub async fn create_market(
        &self,
        mut req: CreatePredictionMarketRequest,
    ) -> Result<PredictionMarketResponse, AppError> {
        let id = Uuid::new_v4();
        let slug = format!("pm-{}", id.simple());

        if req.oracle_address.is_empty() {
            req.oracle_address = self.test_oracle_address.clone();
        }

        if req.question_id.is_empty() {
            req.question_id = format!("0x{}", hex::encode(Uuid::new_v4().as_bytes()));
        }

        // Deterministically derive canonical CTF condition ID and position token IDs
        let oracle_bytes = parse_address(&req.oracle_address).unwrap_or([0u8; 20]);
        let q_bytes = parse_bytes32(&req.question_id).unwrap_or([0u8; 32]);
        let cond_bytes = derive_condition_id(&oracle_bytes, &q_bytes, 2);
        let coll_yes = derive_collection_id(&[0u8; 32], &cond_bytes, 1);
        let coll_no = derive_collection_id(&[0u8; 32], &cond_bytes, 2);
        let collateral_bytes =
            parse_address(&self.blockchain.makar_coin_address).unwrap_or([0u8; 20]);
        let yes_pos = derive_position_id(&collateral_bytes, &coll_yes);
        let no_pos = derive_position_id(&collateral_bytes, &coll_no);

        if req.condition_id.is_empty() {
            req.condition_id = bytes32_to_hex(&cond_bytes);
        }
        if req.yes_token_id.is_empty() {
            req.yes_token_id = bytes32_to_hex(&yes_pos);
        }
        if req.no_token_id.is_empty() {
            req.no_token_id = bytes32_to_hex(&no_pos);
        }

        // Prepare condition on-chain via TestOracle
        self.blockchain
            .prepare_market_onchain(&req.oracle_address, &self.ctf_address, &req.question_id)
            .await
            .map_err(|e| AppError::Internal(format!("Failed to prepare market on-chain: {}", e)))?;

        self.orderbook
            .link_market(&req.yes_token_id, &req.no_token_id, &req.condition_id);

        let market = PredictionMarket {
            id,
            slug,
            title: req.title,
            category: req.category,
            description: req.description,
            oracle_address: req.oracle_address,
            question_id: req.question_id,
            condition_id: req.condition_id,
            yes_token_id: req.yes_token_id,
            no_token_id: req.no_token_id,
            end_date: req.end_date,
            status: MarketStatus::Open,
            resolved_outcome: None,
            created_at: Utc::now(),
        };

        self.repo.create_market(&market).await?;
        Ok(market.into())
    }

    pub async fn list_markets(&self) -> Result<Vec<PredictionMarketResponse>, AppError> {
        let markets = self.repo.list_markets().await?;
        Ok(markets.into_iter().map(Into::into).collect())
    }

    pub async fn get_market(&self, id: &Uuid) -> Result<PredictionMarketResponse, AppError> {
        let market = self
            .repo
            .get_market_by_id(id)
            .await?
            .ok_or_else(|| AppError::NotFound(format!("Prediction market {} not found", id)))?;
        Ok(market.into())
    }

    pub async fn create_market_group(
        &self,
        req: CreateMarketGroupRequest,
    ) -> Result<MarketGroupResponse, AppError> {
        let title = req.title.trim().to_string();
        if title.is_empty() {
            return Err(AppError::BadRequest(
                "Market group title cannot be empty".to_string(),
            ));
        }

        let category = if req.category.trim().is_empty() {
            "General".to_string()
        } else {
            req.category.trim().to_string()
        };

        if req.candidates.len() < 2 {
            return Err(AppError::BadRequest(
                "A market group must contain at least 2 candidates/outcomes".to_string(),
            ));
        }

        for (idx, c) in req.candidates.iter().enumerate() {
            if c.name.trim().is_empty() {
                return Err(AppError::BadRequest(format!(
                    "Candidate at index {} has an empty name",
                    idx + 1
                )));
            }
        }

        let group_id = Uuid::new_v4();
        let market_id = if req.market_id.trim().is_empty() {
            format!("pmg-{}", group_id.simple())
        } else {
            req.market_id.trim().to_string()
        };

        let group = MarketGroup {
            id: group_id,
            market_id,
            title,
            category,
            description: req.description.trim().to_string(),
            status: MarketStatus::Open,
            resolved_candidate_id: None,
            created_at: Utc::now(),
        };

        let default_oracle = &self.test_oracle_address;
        let oracle_bytes = parse_address(default_oracle).unwrap_or([0u8; 20]);
        let collateral_bytes =
            parse_address(&self.blockchain.makar_coin_address).unwrap_or([0u8; 20]);

        let mut candidates = Vec::new();
        for mut c in req.candidates {
            if c.question_id.is_empty() {
                c.question_id = format!("0x{}", hex::encode(Uuid::new_v4().as_bytes()));
            }

            let q_bytes = parse_bytes32(&c.question_id).unwrap_or([0u8; 32]);
            let cond_bytes = derive_condition_id(&oracle_bytes, &q_bytes, 2);
            let coll_yes = derive_collection_id(&[0u8; 32], &cond_bytes, 1);
            let coll_no = derive_collection_id(&[0u8; 32], &cond_bytes, 2);
            let yes_pos = derive_position_id(&collateral_bytes, &coll_yes);
            let no_pos = derive_position_id(&collateral_bytes, &coll_no);

            if c.condition_id.is_empty() {
                c.condition_id = bytes32_to_hex(&cond_bytes);
            }
            if c.yes_token_id.is_empty() {
                c.yes_token_id = bytes32_to_hex(&yes_pos);
            }
            if c.no_token_id.is_empty() {
                c.no_token_id = bytes32_to_hex(&no_pos);
            }

            self.blockchain
                .prepare_market_onchain(default_oracle, &self.ctf_address, &c.question_id)
                .await
                .map_err(|e| {
                    AppError::Internal(format!(
                        "Failed to prepare candidate '{}' on-chain: {}",
                        c.name, e
                    ))
                })?;

            self.orderbook
                .link_market(&c.yes_token_id, &c.no_token_id, &c.condition_id);

            candidates.push(MarketGroupCandidate {
                id: Uuid::new_v4(),
                market_group_id: group_id,
                name: c.name,
                question_id: c.question_id,
                condition_id: c.condition_id,
                yes_token_id: c.yes_token_id,
                no_token_id: c.no_token_id,
            });
        }

        self.repo.create_market_group(&group, &candidates).await?;

        Ok(MarketGroupResponse {
            id: group.id,
            market_id: group.market_id,
            title: group.title,
            category: group.category,
            description: group.description,
            status: group.status,
            resolved_candidate_id: group.resolved_candidate_id,
            candidates: candidates.into_iter().map(Into::into).collect(),
            created_at: group.created_at,
        })
    }

    pub async fn list_market_groups(&self) -> Result<Vec<MarketGroupResponse>, AppError> {
        let groups = self.repo.list_market_groups().await?;
        let responses = groups
            .into_iter()
            .map(|(g, cands)| MarketGroupResponse {
                id: g.id,
                market_id: g.market_id,
                title: g.title,
                category: g.category,
                description: g.description,
                status: g.status,
                resolved_candidate_id: g.resolved_candidate_id,
                candidates: cands.into_iter().map(Into::into).collect(),
                created_at: g.created_at,
            })
            .collect();
        Ok(responses)
    }

    pub async fn place_order(
        &self,
        req: PlacePredictionOrderRequest,
    ) -> Result<SignedOrder, AppError> {
        if req.price_bps < 1 || req.price_bps > 99 {
            return Err(AppError::BadRequest(
                "Order price must be between 1¢ and 99¢".to_string(),
            ));
        }

        if req.quantity <= 0 {
            return Err(AppError::BadRequest(
                "Order quantity must be greater than 0".to_string(),
            ));
        }

        // Verify that the market / outcome token is open for trading
        let mid_str = req.market_id.to_string();
        let is_open = self
            .repo
            .is_market_or_token_open(&mid_str, &req.order.token_id)
            .await?;
        if !is_open {
            return Err(AppError::BadRequest(
                "Trading is disabled: Market is resolved or closed".to_string(),
            ));
        }

        // Verify EIP-712 signature
        let is_valid = verify_order_signature(&req.order, &self.verifying_contract, self.chain_id)?;
        if !is_valid {
            return Err(AppError::Unauthorized(
                "Invalid EIP-712 order signature".to_string(),
            ));
        }

        // Verify maker balance (collateral for BUY, outcome tokens for SELL)
        let maker = req.order.maker.trim();
        match req.order.side {
            OrderSide::Buy => {
                let required_collateral = (req.price_bps as f64 * req.quantity as f64) / 100.0;
                let has_balance = self
                    .blockchain
                    .check_maker_collateral_balance(
                        &self.blockchain.makar_coin_address,
                        maker,
                        required_collateral,
                    )
                    .await;
                if !has_balance {
                    return Err(AppError::BadRequest(format!(
                        "Insufficient MakarCoin balance: Required {} MKR collateral to place this order",
                        required_collateral
                    )));
                }
            }
            OrderSide::Sell => {
                let required_shares = req.quantity as f64;
                let has_balance = self
                    .blockchain
                    .check_maker_outcome_balance(
                        &self.ctf_address,
                        maker,
                        &req.order.token_id,
                        required_shares,
                    )
                    .await;
                if !has_balance {
                    return Err(AppError::BadRequest(format!(
                        "Insufficient outcome token balance: Required {} shares to place this SELL order",
                        req.quantity
                    )));
                }
            }
        }

        let signed_order = SignedOrder {
            id: Uuid::new_v4(),
            market_id: req.market_id,
            token_id: req.order.token_id.clone(),
            maker: req.order.maker,
            taker: req.order.taker,
            maker_amount: req.order.maker_amount,
            taker_amount: req.order.taker_amount,
            side: req.order.side,
            price_bps: req.price_bps,
            quantity: req.quantity,
            filled_quantity: 0,
            fee_rate_bps: req.order.fee_rate_bps,
            nonce: req.order.nonce,
            expiration: req.order.expiration,
            signature: req.order.signature,
            status: OrderStatus::Open,
            created_at: Utc::now(),
        };

        // Ensure token pair is linked in orderbook
        if self
            .orderbook
            .get_linked_outcome(&req.order.token_id)
            .is_none()
        {
            if let Ok(Some((yes_id, no_id, cond_id, _))) =
                self.repo.get_token_link(&req.order.token_id).await
            {
                self.orderbook.link_market(&yes_id, &no_id, &cond_id);
            }
        }

        // Place into CLOB matching engine
        let (matches, remaining_order) = self.orderbook.place_order(signed_order.clone());

        // Update resting maker orders in SQLite and queue settlements
        for m in &matches {
            match m {
                super::orderbook::OrderMatch::Direct(direct) => {
                    let resting = match signed_order.side {
                        OrderSide::Buy => &direct.sell_order,
                        OrderSide::Sell => &direct.buy_order,
                    };
                    self.repo
                        .update_order_fill(&resting.id, resting.filled_quantity, resting.status)
                        .await?;

                    self.settlement
                        .push(super::orderbook::OrderMatch::Direct(direct.clone()))
                        .await;
                }
                super::orderbook::OrderMatch::Mint(mint) => {
                    let resting = if signed_order.token_id == mint.buy_yes_order.token_id {
                        &mint.buy_no_order
                    } else {
                        &mint.buy_yes_order
                    };
                    self.repo
                        .update_order_fill(&resting.id, resting.filled_quantity, resting.status)
                        .await?;

                    self.settlement
                        .push(super::orderbook::OrderMatch::Mint(mint.clone()))
                        .await;
                }
            }
        }

        let final_order = remaining_order.unwrap_or_else(|| {
            let mut o = signed_order.clone();
            o.status = OrderStatus::Filled;
            o.filled_quantity = o.quantity;
            o
        });

        self.repo.save_order(&final_order).await?;

        Ok(final_order)
    }

    pub async fn load_market_links(&self) -> Result<(), AppError> {
        let markets = self.repo.list_markets().await?;
        let collateral_bytes =
            parse_address(&self.blockchain.makar_coin_address).unwrap_or([0u8; 20]);

        for mut m in markets {
            let cond_bytes = parse_bytes32(&m.condition_id).unwrap_or([0u8; 32]);
            let coll_yes = derive_collection_id(&[0u8; 32], &cond_bytes, 1);
            let coll_no = derive_collection_id(&[0u8; 32], &cond_bytes, 2);
            let yes_pos = bytes32_to_hex(&derive_position_id(&collateral_bytes, &coll_yes));
            let no_pos = bytes32_to_hex(&derive_position_id(&collateral_bytes, &coll_no));

            if m.yes_token_id != yes_pos || m.no_token_id != no_pos {
                tracing::info!(
                    "Updating market {} token IDs to match active deployment: YES {} -> {}, NO {} -> {}",
                    m.id, m.yes_token_id, yes_pos, m.no_token_id, no_pos
                );
                let _ = self
                    .repo
                    .update_market_tokens(&m.id, &yes_pos, &no_pos)
                    .await;
                m.yes_token_id = yes_pos;
                m.no_token_id = no_pos;
            }

            self.orderbook
                .link_market(&m.yes_token_id, &m.no_token_id, &m.condition_id);
        }

        let groups = self.repo.list_market_groups().await?;
        for (_g, candidates) in &groups {
            for c in candidates {
                let cond_bytes = parse_bytes32(&c.condition_id).unwrap_or([0u8; 32]);
                let coll_yes = derive_collection_id(&[0u8; 32], &cond_bytes, 1);
                let coll_no = derive_collection_id(&[0u8; 32], &cond_bytes, 2);
                let yes_pos = bytes32_to_hex(&derive_position_id(&collateral_bytes, &coll_yes));
                let no_pos = bytes32_to_hex(&derive_position_id(&collateral_bytes, &coll_no));

                if c.yes_token_id != yes_pos || c.no_token_id != no_pos {
                    let _ = self
                        .repo
                        .update_candidate_tokens(&c.id, &yes_pos, &no_pos)
                        .await;
                }

                self.orderbook
                    .link_market(&yes_pos, &no_pos, &c.condition_id);
            }
        }
        Ok(())
    }

    pub fn get_orderbook_depth(&self, token_id: &str) -> PredictionOrderBookDepth {
        self.orderbook.get_depth(token_id)
    }

    pub async fn resolve_market(
        &self,
        id: &Uuid,
        req: ResolveMarketRequest,
    ) -> Result<(), AppError> {
        let market = self
            .repo
            .get_market_by_id(id)
            .await?
            .ok_or_else(|| AppError::NotFound(format!("Market {} not found", id)))?;

        // 1. Resolve on-chain via TestOracle
        self.blockchain
            .resolve_market_onchain(
                &market.oracle_address,
                &self.ctf_address,
                &market.question_id,
                req.outcome,
            )
            .await
            .map_err(|e| AppError::Internal(format!("Failed to resolve market on-chain: {}", e)))?;

        // 2. Update status in database
        self.repo.resolve_market(id, req.outcome).await?;

        // 3. Flush in-memory orderbook depth
        self.orderbook
            .flush_tokens(&[&market.yes_token_id, &market.no_token_id]);

        // 4. Cancel open orders for those tokens in SQLite
        self.repo
            .cancel_open_orders_for_tokens(&[&market.yes_token_id, &market.no_token_id])
            .await?;

        info!(
            "Market {} resolved to {:?} and orderbook flushed",
            id, req.outcome
        );
        Ok(())
    }

    pub async fn resolve_market_group(
        &self,
        group_id: &Uuid,
        winning_candidate_id: &Uuid,
    ) -> Result<(), AppError> {
        let (group, candidates) = self
            .repo
            .get_market_group_by_id(group_id)
            .await?
            .ok_or_else(|| AppError::NotFound(format!("Market group {} not found", group_id)))?;

        let default_oracle = &self.test_oracle_address;

        // Resolve each candidate on-chain
        for cand in &candidates {
            let outcome = if cand.id == *winning_candidate_id {
                Outcome::Yes
            } else {
                Outcome::No
            };
            self.blockchain
                .resolve_market_onchain(
                    default_oracle,
                    &self.ctf_address,
                    &cand.question_id,
                    outcome,
                )
                .await
                .map_err(|e| {
                    AppError::Internal(format!(
                        "Failed to resolve candidate '{}' on-chain: {}",
                        cand.name, e
                    ))
                })?;
        }

        // Update database
        self.repo
            .resolve_market_group(group_id, winning_candidate_id)
            .await?;

        // Flush in-memory orderbook depth for all candidate tokens
        let mut token_ids = Vec::new();
        for cand in &candidates {
            token_ids.push(cand.yes_token_id.as_str());
            token_ids.push(cand.no_token_id.as_str());
        }
        self.orderbook.flush_tokens(&token_ids);
        self.repo.cancel_open_orders_for_tokens(&token_ids).await?;

        info!(
            "Market group {} resolved to candidate {}",
            group.id, winning_candidate_id
        );
        Ok(())
    }

    pub async fn get_user_balances(&self, address: &str) -> Result<UserBalancesResponse, AppError> {
        let collateral_balance = self
            .blockchain
            .get_erc20_balance(&self.blockchain.makar_coin_address, address)
            .await;

        let markets = self.repo.list_markets().await?;
        let mut outcome_balances = HashMap::new();

        for m in markets.iter() {
            let yes_bal = self
                .blockchain
                .get_erc1155_balance(&self.ctf_address, address, &m.yes_token_id)
                .await;
            let no_bal = self
                .blockchain
                .get_erc1155_balance(&self.ctf_address, address, &m.no_token_id)
                .await;

            outcome_balances.insert(m.yes_token_id.clone(), yes_bal);
            outcome_balances.insert(m.no_token_id.clone(), no_bal);
        }

        let groups = self.repo.list_market_groups().await?;
        for (_g, candidates) in groups.iter() {
            for c in candidates {
                let yes_bal = self
                    .blockchain
                    .get_erc1155_balance(&self.ctf_address, address, &c.yes_token_id)
                    .await;
                let no_bal = self
                    .blockchain
                    .get_erc1155_balance(&self.ctf_address, address, &c.no_token_id)
                    .await;

                if yes_bal != 0.0 {
                    outcome_balances.insert(c.yes_token_id.clone(), yes_bal);
                }

                if no_bal != 0.0 {
                    outcome_balances.insert(c.no_token_id.clone(), no_bal);
                }
            }
        }

        Ok(UserBalancesResponse {
            address: address.to_string(),
            collateral_balance,
            outcome_balances,
        })
    }

    pub async fn redeem_positions(
        &self,
        req: RedeemPositionsRequest,
    ) -> Result<RedeemPositionsResponse, AppError> {
        let index_sets = req.index_sets.unwrap_or_else(|| vec![1, 2]);
        let tx_hash = self
            .blockchain
            .redeem_positions_onchain(
                &self.ctf_address,
                &self.blockchain.makar_coin_address,
                &req.condition_id,
                &req.user_address,
                &index_sets,
            )
            .await
            .map_err(|e| AppError::Internal(format!("Redeem failed: {}", e)))?;

        Ok(RedeemPositionsResponse {
            tx_hash,
            condition_id: req.condition_id,
            message: "Successfully redeemed winning positions for MakarCoin collateral".to_string(),
        })
    }

    pub async fn deploy_user_account(
        &self,
        owner: &str,
    ) -> Result<DeployAccountResponse, AppError> {
        let owner_clean = owner.trim();
        if owner_clean.is_empty() {
            return Err(AppError::BadRequest(
                "Owner address is required".to_string(),
            ));
        }

        if self.account_factory_address.is_empty() {
            return Err(AppError::Internal(
                "Account factory address not configured".to_string(),
            ));
        }

        let account = self
            .blockchain
            .compute_account_address(&self.account_factory_address, owner_clean)
            .await
            .map_err(|e| AppError::Internal(format!("Failed to compute account address: {}", e)))?;

        let is_deployed = self.blockchain.is_contract_deployed(&account).await;
        if is_deployed {
            return Ok(DeployAccountResponse {
                tx_hash: "0xAlreadyDeployed".to_string(),
                account,
                message: "Account is already deployed on-chain".to_string(),
            });
        }

        let tx_hash = self
            .blockchain
            .deploy_smart_account(&self.account_factory_address, owner_clean)
            .await
            .map_err(|e| AppError::Internal(format!("Account deployment failed: {}", e)))?;

        Ok(DeployAccountResponse {
            tx_hash,
            account,
            message: "Successfully deployed Smart Account on-chain".to_string(),
        })
    }

    /// Whether `signer` may act for `recipient`: it is the recipient itself, or the owner of the
    /// recipient's SimpleAccount (the frontend mints to the smart account its wallet key owns).
    async fn signer_controls_address(&self, signer: &str, recipient: &str) -> bool {
        let recipient = recipient.trim().to_lowercase();
        if signer == recipient {
            return true;
        }
        if self.account_factory_address.is_empty() {
            return false;
        }
        match self
            .blockchain
            .compute_account_address(&self.account_factory_address, signer)
            .await
        {
            Ok(account) => account.to_lowercase() == recipient,
            Err(_) => false,
        }
    }

    pub async fn request_faucet(&self, req: FaucetRequest) -> Result<FaucetOutcome, AppError> {
        let recipient = req.recipient.trim();
        if recipient.is_empty() {
            return Err(AppError::BadRequest(
                "Recipient address is required".to_string(),
            ));
        }

        let amount = req.amount.unwrap_or(1000);
        if amount == 0 || amount > 100_000 {
            return Err(AppError::BadRequest(
                "Faucet amount must be between 1 and 100,000 MKR".to_string(),
            ));
        }
        parse_address(recipient)?;

        // The recipient's key must sign FaucetRequest(recipient, amount, deadline).
        let (signature, deadline) = match (req.signature.as_deref(), req.deadline) {
            (Some(sig), Some(deadline)) if !sig.trim().is_empty() => (sig, deadline),
            _ => {
                return Err(AppError::Unauthorized(
                    "Faucet request must carry an EIP-712 signature and deadline".to_string(),
                ))
            }
        };
        if !auth_deadline_is_valid(deadline, unix_now()) {
            return Err(AppError::Unauthorized(
                "Faucet signature deadline is expired or more than 10 minutes ahead".to_string(),
            ));
        }
        let signer = recover_faucet_request_signer(
            recipient,
            amount,
            deadline,
            signature,
            &self.verifying_contract,
            self.chain_id,
        )
        .map_err(|_| AppError::Unauthorized("Invalid faucet signature".to_string()))?;
        if !self.signer_controls_address(&signer, recipient).await {
            return Err(AppError::Unauthorized(
                "Faucet request must be signed by the recipient's key".to_string(),
            ));
        }

        // One mint per recipient per minute: reserve the slot now, release it if the mint fails.
        let key = recipient.to_lowercase();
        let now = Instant::now();
        {
            let mut last = self.faucet_last_mint.lock();
            last.retain(|_, t| now.duration_since(*t) < FAUCET_COOLDOWN);
            if let Some(t) = last.get(&key) {
                let left = FAUCET_COOLDOWN.saturating_sub(now.duration_since(*t));
                return Ok(FaucetOutcome::RateLimited {
                    retry_after_secs: left.as_secs().max(1),
                });
            }
            last.insert(key.clone(), now);
        }

        match self.mint_from_faucet(recipient, amount).await {
            Ok(res) => Ok(FaucetOutcome::Minted(res)),
            Err(e) => {
                let mut last = self.faucet_last_mint.lock();
                if last.get(&key) == Some(&now) {
                    last.remove(&key);
                }
                Err(e)
            }
        }
    }

    async fn mint_from_faucet(
        &self,
        recipient: &str,
        amount: u64,
    ) -> Result<FaucetResponse, AppError> {
        // If account factory is configured, ensure account is deployed if recipient is not deployed
        if !self.account_factory_address.is_empty() {
            let is_deployed = self.blockchain.is_contract_deployed(recipient).await;
            if !is_deployed {
                let _ = self
                    .blockchain
                    .deploy_smart_account(&self.account_factory_address, recipient)
                    .await;
            }
        }

        let tx_hash = self
            .blockchain
            .mint_makar_coins(recipient, amount)
            .await
            .map_err(|e| AppError::Internal(format!("Faucet mint failed: {}", e)))?;

        Ok(FaucetResponse {
            tx_hash,
            recipient: recipient.to_string(),
            amount,
            message: format!("Successfully minted {} MakarCoins to {}", amount, recipient),
        })
    }

    pub async fn list_user_orders(
        &self,
        maker: &str,
        limit: Option<i64>,
    ) -> Result<Vec<SignedOrder>, AppError> {
        self.repo.list_user_orders(maker, limit).await
    }

    pub async fn list_user_trades(
        &self,
        user_address: &str,
        limit: Option<i64>,
    ) -> Result<Vec<super::model::PredictionTrade>, AppError> {
        self.repo.list_user_trades(user_address, limit).await
    }

    /// Cancel an order. The request must carry a `CancelOrder(orderId, deadline)` signature by
    /// the same key that signed the order; otherwise 401 and the order is left untouched.
    pub async fn cancel_order(
        &self,
        id: &Uuid,
        req: &CancelPredictionOrderRequest,
    ) -> Result<(), AppError> {
        let (signature, deadline) = match (req.signature.as_deref(), req.deadline) {
            (Some(sig), Some(deadline)) if !sig.trim().is_empty() => (sig, deadline),
            _ => {
                return Err(AppError::Unauthorized(
                    "Cancel must carry an EIP-712 signature and deadline".to_string(),
                ))
            }
        };
        if !auth_deadline_is_valid(deadline, unix_now()) {
            return Err(AppError::Unauthorized(
                "Cancel signature deadline is expired or more than 10 minutes ahead".to_string(),
            ));
        }

        let order = self
            .repo
            .get_order_by_id(id)
            .await?
            .ok_or_else(|| AppError::NotFound(format!("Order {} not found", id)))?;

        let order_payload = EIP712OrderPayload {
            maker: order.maker.clone(),
            taker: order.taker.clone(),
            token_id: order.token_id.clone(),
            maker_amount: order.maker_amount.clone(),
            taker_amount: order.taker_amount.clone(),
            side: order.side,
            fee_rate_bps: order.fee_rate_bps,
            nonce: order.nonce,
            expiration: order.expiration,
            signature: order.signature.clone(),
        };
        let order_signer =
            recover_order_signer(&order_payload, &self.verifying_contract, self.chain_id).map_err(
                |e| AppError::Internal(format!("Stored order signature unusable: {}", e)),
            )?;
        let cancel_signer = recover_cancel_order_signer(
            &id.to_string(),
            deadline,
            signature,
            &self.verifying_contract,
            self.chain_id,
        )
        .map_err(|_| AppError::Unauthorized("Invalid cancel signature".to_string()))?;
        if cancel_signer != order_signer {
            return Err(AppError::Unauthorized(
                "Cancel must be signed by the key that signed the order".to_string(),
            ));
        }

        self.orderbook.cancel_order(&order.token_id, id);
        self.repo.cancel_order(id).await
    }
}

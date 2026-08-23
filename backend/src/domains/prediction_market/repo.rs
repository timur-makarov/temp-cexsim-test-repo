use chrono::{DateTime, Utc};
use sqlx::{Pool, Sqlite};
use uuid::Uuid;

use super::model::{
    MarketGroup, MarketGroupCandidate, MarketStatus, Outcome, PredictionMarket, PredictionTrade,
    SignedOrder,
};
use crate::error::AppError;

#[derive(Clone)]
pub struct PredictionMarketRepo {
    pool: Pool<Sqlite>,
}

impl PredictionMarketRepo {
    pub fn new(pool: Pool<Sqlite>) -> Self {
        Self { pool }
    }

    pub async fn init_tables(&self) -> Result<(), AppError> {
        sqlx::query(
            r#"
            CREATE TABLE IF NOT EXISTS prediction_markets (
                id TEXT PRIMARY KEY,
                slug TEXT NOT NULL UNIQUE,
                title TEXT NOT NULL,
                category TEXT NOT NULL,
                description TEXT NOT NULL,
                oracle_address TEXT NOT NULL,
                question_id TEXT NOT NULL UNIQUE,
                condition_id TEXT NOT NULL UNIQUE,
                yes_token_id TEXT NOT NULL,
                no_token_id TEXT NOT NULL,
                end_date TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'OPEN',
                resolved_outcome TEXT,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS prediction_market_groups (
                id TEXT PRIMARY KEY,
                market_id TEXT NOT NULL UNIQUE,
                title TEXT NOT NULL,
                category TEXT NOT NULL,
                description TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'OPEN',
                resolved_candidate_id TEXT,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS prediction_market_group_candidates (
                id TEXT PRIMARY KEY,
                market_group_id TEXT NOT NULL,
                name TEXT NOT NULL,
                question_id TEXT NOT NULL,
                condition_id TEXT NOT NULL,
                yes_token_id TEXT NOT NULL,
                no_token_id TEXT NOT NULL,
                FOREIGN KEY (market_group_id) REFERENCES prediction_market_groups(id)
            );

            CREATE TABLE IF NOT EXISTS prediction_orders (
                id TEXT PRIMARY KEY,
                market_id TEXT NOT NULL,
                token_id TEXT NOT NULL,
                maker TEXT NOT NULL,
                taker TEXT NOT NULL,
                maker_amount TEXT NOT NULL,
                taker_amount TEXT NOT NULL,
                side TEXT NOT NULL,
                price_bps INTEGER NOT NULL,
                quantity INTEGER NOT NULL,
                filled_quantity INTEGER NOT NULL DEFAULT 0,
                fee_rate_bps INTEGER NOT NULL,
                nonce INTEGER NOT NULL,
                expiration INTEGER NOT NULL,
                signature TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'OPEN',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS prediction_trades (
                id TEXT PRIMARY KEY,
                market_id TEXT NOT NULL,
                token_id TEXT NOT NULL,
                buyer TEXT NOT NULL,
                seller TEXT NOT NULL,
                price_bps INTEGER NOT NULL,
                quantity INTEGER NOT NULL,
                collateral_amount INTEGER NOT NULL,
                tx_hash TEXT,
                created_at TEXT NOT NULL
            );
            "#,
        )
        .execute(&self.pool)
        .await
        .map_err(|e| {
            AppError::Internal(format!(
                "Failed to initialize prediction market tables: {}",
                e
            ))
        })?;

        Ok(())
    }

    pub async fn create_market(&self, market: &PredictionMarket) -> Result<(), AppError> {
        let id_str = market.id.to_string();
        let end_date_str = market.end_date.to_rfc3339();
        let status_str = market.status.to_string();
        let outcome_str = market.resolved_outcome.map(|o| o.to_string());
        let created_at_str = market.created_at.to_rfc3339();

        sqlx::query(
            r#"
            INSERT INTO prediction_markets (
                id, slug, title, category, description, oracle_address,
                question_id, condition_id, yes_token_id, no_token_id,
                end_date, status, resolved_outcome, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            "#,
        )
        .bind(id_str)
        .bind(&market.slug)
        .bind(&market.title)
        .bind(&market.category)
        .bind(&market.description)
        .bind(&market.oracle_address)
        .bind(&market.question_id)
        .bind(&market.condition_id)
        .bind(&market.yes_token_id)
        .bind(&market.no_token_id)
        .bind(end_date_str)
        .bind(status_str)
        .bind(outcome_str)
        .bind(created_at_str)
        .execute(&self.pool)
        .await
        .map_err(AppError::Database)?;

        Ok(())
    }

    pub async fn list_markets(&self) -> Result<Vec<PredictionMarket>, AppError> {
        let rows = sqlx::query_as::<
            _,
            (
                String,
                String,
                String,
                String,
                String,
                String,
                String,
                String,
                String,
                String,
                String,
                String,
                Option<String>,
                String,
            ),
        >(
            r#"
            SELECT id, slug, title, category, description, oracle_address,
                   question_id, condition_id, yes_token_id, no_token_id,
                   end_date, status, resolved_outcome, created_at
            FROM prediction_markets
            ORDER BY created_at DESC
            "#,
        )
        .fetch_all(&self.pool)
        .await
        .map_err(AppError::Database)?;

        let mut markets = Vec::new();
        for r in rows {
            markets.push(PredictionMarket {
                id: Uuid::parse_str(&r.0).unwrap_or_default(),
                slug: r.1,
                title: r.2,
                category: r.3,
                description: r.4,
                oracle_address: r.5,
                question_id: r.6,
                condition_id: r.7,
                yes_token_id: r.8,
                no_token_id: r.9,
                end_date: DateTime::parse_from_rfc3339(&r.10)
                    .map(|dt| dt.with_timezone(&Utc))
                    .unwrap_or_else(|_| Utc::now()),
                status: MarketStatus::from(r.11),
                resolved_outcome: r.12.map(Outcome::from),
                created_at: DateTime::parse_from_rfc3339(&r.13)
                    .map(|dt| dt.with_timezone(&Utc))
                    .unwrap_or_else(|_| Utc::now()),
            });
        }

        Ok(markets)
    }

    pub async fn get_market_by_id(&self, id: &Uuid) -> Result<Option<PredictionMarket>, AppError> {
        let id_str = id.to_string();
        let row = sqlx::query_as::<
            _,
            (
                String,
                String,
                String,
                String,
                String,
                String,
                String,
                String,
                String,
                String,
                String,
                String,
                Option<String>,
                String,
            ),
        >(
            r#"
            SELECT id, slug, title, category, description, oracle_address,
                   question_id, condition_id, yes_token_id, no_token_id,
                   end_date, status, resolved_outcome, created_at
            FROM prediction_markets
            WHERE id = ?
            "#,
        )
        .bind(id_str)
        .fetch_optional(&self.pool)
        .await
        .map_err(AppError::Database)?;

        Ok(row.map(|r| PredictionMarket {
            id: Uuid::parse_str(&r.0).unwrap_or_default(),
            slug: r.1,
            title: r.2,
            category: r.3,
            description: r.4,
            oracle_address: r.5,
            question_id: r.6,
            condition_id: r.7,
            yes_token_id: r.8,
            no_token_id: r.9,
            end_date: DateTime::parse_from_rfc3339(&r.10)
                .map(|dt| dt.with_timezone(&Utc))
                .unwrap_or_else(|_| Utc::now()),
            status: MarketStatus::from(r.11),
            resolved_outcome: r.12.map(Outcome::from),
            created_at: DateTime::parse_from_rfc3339(&r.13)
                .map(|dt| dt.with_timezone(&Utc))
                .unwrap_or_else(|_| Utc::now()),
        }))
    }

    pub async fn resolve_market(&self, id: &Uuid, outcome: Outcome) -> Result<(), AppError> {
        let id_str = id.to_string();
        let outcome_str = outcome.to_string();

        sqlx::query(
            r#"
            UPDATE prediction_markets
            SET status = 'RESOLVED', resolved_outcome = ?
            WHERE id = ?
            "#,
        )
        .bind(outcome_str)
        .bind(id_str)
        .execute(&self.pool)
        .await
        .map_err(AppError::Database)?;

        Ok(())
    }

    pub async fn update_market_tokens(
        &self,
        id: &Uuid,
        yes_token_id: &str,
        no_token_id: &str,
    ) -> Result<(), AppError> {
        let id_str = id.to_string();
        sqlx::query(
            r#"
            UPDATE prediction_markets
            SET yes_token_id = ?, no_token_id = ?
            WHERE id = ?
            "#,
        )
        .bind(yes_token_id)
        .bind(no_token_id)
        .bind(id_str)
        .execute(&self.pool)
        .await
        .map_err(AppError::Database)?;

        Ok(())
    }

    pub async fn update_candidate_tokens(
        &self,
        id: &Uuid,
        yes_token_id: &str,
        no_token_id: &str,
    ) -> Result<(), AppError> {
        let id_str = id.to_string();
        sqlx::query(
            r#"
            UPDATE prediction_market_group_candidates
            SET yes_token_id = ?, no_token_id = ?
            WHERE id = ?
            "#,
        )
        .bind(yes_token_id)
        .bind(no_token_id)
        .bind(id_str)
        .execute(&self.pool)
        .await
        .map_err(AppError::Database)?;

        Ok(())
    }

    pub async fn create_market_group(
        &self,
        group: &MarketGroup,
        candidates: &[MarketGroupCandidate],
    ) -> Result<(), AppError> {
        let group_id_str = group.id.to_string();
        let status_str = group.status.to_string();
        let created_at_str = group.created_at.to_rfc3339();

        sqlx::query(
            r#"
            INSERT INTO prediction_market_groups (
                id, market_id, title, category, description, status, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            "#,
        )
        .bind(&group_id_str)
        .bind(&group.market_id)
        .bind(&group.title)
        .bind(&group.category)
        .bind(&group.description)
        .bind(status_str)
        .bind(created_at_str)
        .execute(&self.pool)
        .await
        .map_err(AppError::Database)?;

        for c in candidates {
            let cid_str = c.id.to_string();
            sqlx::query(
                r#"
                INSERT INTO prediction_market_group_candidates (
                    id, market_group_id, name, question_id, condition_id, yes_token_id, no_token_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                "#,
            )
            .bind(cid_str)
            .bind(&group_id_str)
            .bind(&c.name)
            .bind(&c.question_id)
            .bind(&c.condition_id)
            .bind(&c.yes_token_id)
            .bind(&c.no_token_id)
            .execute(&self.pool)
            .await
            .map_err(AppError::Database)?;
        }

        Ok(())
    }

    pub async fn list_market_groups(
        &self,
    ) -> Result<Vec<(MarketGroup, Vec<MarketGroupCandidate>)>, AppError> {
        let group_rows = sqlx::query_as::<_, (
            String, String, String, String, String, String, Option<String>, String
        )>(
            r#"
            SELECT id, market_id, title, category, description, status, resolved_candidate_id, created_at
            FROM prediction_market_groups
            ORDER BY created_at DESC
            "#,
        )
        .fetch_all(&self.pool)
        .await
        .map_err(AppError::Database)?;

        let mut results = Vec::new();
        for gr in group_rows {
            let gid = Uuid::parse_str(&gr.0).unwrap_or_default();
            let gid_str = gid.to_string();

            let cand_rows = sqlx::query_as::<_, (String, String, String, String, String, String, String)>(
                r#"
                SELECT id, market_group_id, name, question_id, condition_id, yes_token_id, no_token_id
                FROM prediction_market_group_candidates
                WHERE market_group_id = ?
                "#,
            )
            .bind(&gid_str)
            .fetch_all(&self.pool)
            .await
            .map_err(AppError::Database)?;

            let candidates: Vec<MarketGroupCandidate> = cand_rows
                .into_iter()
                .map(|cr| MarketGroupCandidate {
                    id: Uuid::parse_str(&cr.0).unwrap_or_default(),
                    market_group_id: gid,
                    name: cr.2,
                    question_id: cr.3,
                    condition_id: cr.4,
                    yes_token_id: cr.5,
                    no_token_id: cr.6,
                })
                .collect();

            let group = MarketGroup {
                id: gid,
                market_id: gr.1,
                title: gr.2,
                category: gr.3,
                description: gr.4,
                status: MarketStatus::from(gr.5),
                resolved_candidate_id: gr.6.and_then(|s| Uuid::parse_str(&s).ok()),
                created_at: DateTime::parse_from_rfc3339(&gr.7)
                    .map(|dt| dt.with_timezone(&Utc))
                    .unwrap_or_else(|_| Utc::now()),
            };

            results.push((group, candidates));
        }

        Ok(results)
    }

    pub async fn save_order(&self, order: &SignedOrder) -> Result<(), AppError> {
        let id_str = order.id.to_string();
        let mid_str = order.market_id.to_string();
        let side_str = order.side.to_string();
        let status_str = order.status.to_string();
        let created_at_str = order.created_at.to_rfc3339();

        sqlx::query(
            r#"
            INSERT INTO prediction_orders (
                id, market_id, token_id, maker, taker, maker_amount, taker_amount,
                side, price_bps, quantity, filled_quantity, fee_rate_bps,
                nonce, expiration, signature, status, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            "#,
        )
        .bind(id_str)
        .bind(mid_str)
        .bind(&order.token_id)
        .bind(&order.maker)
        .bind(&order.taker)
        .bind(&order.maker_amount)
        .bind(&order.taker_amount)
        .bind(side_str)
        .bind(order.price_bps)
        .bind(order.quantity)
        .bind(order.filled_quantity)
        .bind(order.fee_rate_bps)
        .bind(order.nonce)
        .bind(order.expiration)
        .bind(&order.signature)
        .bind(status_str)
        .bind(created_at_str)
        .execute(&self.pool)
        .await
        .map_err(AppError::Database)?;

        Ok(())
    }

    pub async fn save_trade(&self, trade: &PredictionTrade) -> Result<(), AppError> {
        let id_str = trade.id.to_string();
        let mid_str = trade.market_id.to_string();
        let created_at_str = trade.created_at.to_rfc3339();

        sqlx::query(
            r#"
            INSERT INTO prediction_trades (
                id, market_id, token_id, buyer, seller, price_bps, quantity, collateral_amount, tx_hash, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            "#,
        )
        .bind(id_str)
        .bind(mid_str)
        .bind(&trade.token_id)
        .bind(&trade.buyer)
        .bind(&trade.seller)
        .bind(trade.price_bps)
        .bind(trade.quantity)
        .bind(trade.collateral_amount)
        .bind(&trade.tx_hash)
        .bind(created_at_str)
        .execute(&self.pool)
        .await
        .map_err(AppError::Database)?;

        Ok(())
    }

    pub async fn list_trades(&self, market_id: &Uuid) -> Result<Vec<PredictionTrade>, AppError> {
        let mid_str = market_id.to_string();
        let rows = sqlx::query_as::<_, (
            String, String, String, String, String, i64, i64, i64, Option<String>, String
        )>(
            r#"
            SELECT id, market_id, token_id, buyer, seller, price_bps, quantity, collateral_amount, tx_hash, created_at
            FROM prediction_trades
            WHERE market_id = ?
            ORDER BY created_at DESC
            LIMIT 50
            "#,
        )
        .bind(mid_str)
        .fetch_all(&self.pool)
        .await
        .map_err(AppError::Database)?;

        let mut trades = Vec::new();
        for r in rows {
            trades.push(PredictionTrade {
                id: Uuid::parse_str(&r.0).unwrap_or_default(),
                market_id: Uuid::parse_str(&r.1).unwrap_or_default(),
                token_id: r.2,
                buyer: r.3,
                seller: r.4,
                price_bps: r.5,
                quantity: r.6,
                collateral_amount: r.7,
                tx_hash: r.8,
                created_at: DateTime::parse_from_rfc3339(&r.9)
                    .map(|dt| dt.with_timezone(&Utc))
                    .unwrap_or_else(|_| Utc::now()),
            });
        }

        Ok(trades)
    }

    pub async fn list_user_orders(
        &self,
        maker: &str,
        limit: Option<i64>,
    ) -> Result<Vec<SignedOrder>, AppError> {
        use sqlx::Row;
        let maker_clean = maker.trim().to_lowercase();
        let limit = limit.unwrap_or(50).clamp(1, 100);

        let rows = sqlx::query(
            r#"
            SELECT id, market_id, token_id, maker, taker, maker_amount, taker_amount,
                   side, price_bps, quantity, filled_quantity, fee_rate_bps,
                   nonce, expiration, signature, status, created_at
            FROM prediction_orders
            WHERE LOWER(maker) = ?
            ORDER BY created_at DESC
            LIMIT ?
            "#,
        )
        .bind(&maker_clean)
        .bind(limit)
        .fetch_all(&self.pool)
        .await
        .map_err(AppError::Database)?;

        let mut orders = Vec::new();
        for r in rows {
            let id_str: String = r.get(0);
            let mid_str: String = r.get(1);
            let token_id: String = r.get(2);
            let maker: String = r.get(3);
            let taker: String = r.get(4);
            let maker_amount: String = r.get(5);
            let taker_amount: String = r.get(6);
            let side_str: String = r.get(7);
            let price_bps: i64 = r.get(8);
            let quantity: i64 = r.get(9);
            let filled_quantity: i64 = r.get(10);
            let fee_rate_bps: i64 = r.get(11);
            let nonce: i64 = r.get(12);
            let expiration: i64 = r.get(13);
            let signature: String = r.get(14);
            let status_str: String = r.get(15);
            let created_at_str: String = r.get(16);

            orders.push(SignedOrder {
                id: Uuid::parse_str(&id_str).unwrap_or_default(),
                market_id: Uuid::parse_str(&mid_str).unwrap_or_default(),
                token_id,
                maker,
                taker,
                maker_amount,
                taker_amount,
                side: super::model::OrderSide::from(side_str),
                price_bps,
                quantity,
                filled_quantity,
                fee_rate_bps,
                nonce,
                expiration,
                signature,
                status: super::model::OrderStatus::from(status_str),
                created_at: DateTime::parse_from_rfc3339(&created_at_str)
                    .map(|dt| dt.with_timezone(&Utc))
                    .unwrap_or_else(|_| Utc::now()),
            });
        }

        Ok(orders)
    }

    pub async fn list_user_trades(
        &self,
        user_address: &str,
        limit: Option<i64>,
    ) -> Result<Vec<PredictionTrade>, AppError> {
        let addr_clean = user_address.trim().to_lowercase();
        let limit = limit.unwrap_or(50).clamp(1, 100);

        let rows = sqlx::query_as::<_, (
            String, String, String, String, String, i64, i64, i64, Option<String>, String
        )>(
            r#"
            SELECT id, market_id, token_id, buyer, seller, price_bps, quantity, collateral_amount, tx_hash, created_at
            FROM prediction_trades
            WHERE LOWER(buyer) = ? OR LOWER(seller) = ?
            ORDER BY created_at DESC
            LIMIT ?
            "#,
        )
        .bind(&addr_clean)
        .bind(&addr_clean)
        .bind(limit)
        .fetch_all(&self.pool)
        .await
        .map_err(AppError::Database)?;

        let mut trades = Vec::new();
        for r in rows {
            trades.push(PredictionTrade {
                id: Uuid::parse_str(&r.0).unwrap_or_default(),
                market_id: Uuid::parse_str(&r.1).unwrap_or_default(),
                token_id: r.2,
                buyer: r.3,
                seller: r.4,
                price_bps: r.5,
                quantity: r.6,
                collateral_amount: r.7,
                tx_hash: r.8,
                created_at: DateTime::parse_from_rfc3339(&r.9)
                    .map(|dt| dt.with_timezone(&Utc))
                    .unwrap_or_else(|_| Utc::now()),
            });
        }

        Ok(trades)
    }

    pub async fn cancel_order(&self, order_id: &Uuid) -> Result<(), AppError> {
        let id_str = order_id.to_string();
        sqlx::query(
            r#"
            UPDATE prediction_orders
            SET status = 'CANCELLED'
            WHERE id = ? AND status IN ('OPEN', 'PARTIALLY_FILLED')
            "#,
        )
        .bind(id_str)
        .execute(&self.pool)
        .await
        .map_err(AppError::Database)?;

        Ok(())
    }

    pub async fn get_order_by_id(&self, id: &Uuid) -> Result<Option<SignedOrder>, AppError> {
        use sqlx::Row;
        let id_str = id.to_string();
        let row = sqlx::query(
            r#"
            SELECT id, market_id, token_id, maker, taker, maker_amount, taker_amount,
                   side, price_bps, quantity, filled_quantity, fee_rate_bps,
                   nonce, expiration, signature, status, created_at
            FROM prediction_orders
            WHERE id = ?
            "#,
        )
        .bind(id_str)
        .fetch_optional(&self.pool)
        .await
        .map_err(AppError::Database)?;

        Ok(row.map(|r| {
            let id_str: String = r.get(0);
            let mid_str: String = r.get(1);
            let token_id: String = r.get(2);
            let maker: String = r.get(3);
            let taker: String = r.get(4);
            let maker_amount: String = r.get(5);
            let taker_amount: String = r.get(6);
            let side_str: String = r.get(7);
            let price_bps: i64 = r.get(8);
            let quantity: i64 = r.get(9);
            let filled_quantity: i64 = r.get(10);
            let fee_rate_bps: i64 = r.get(11);
            let nonce: i64 = r.get(12);
            let expiration: i64 = r.get(13);
            let signature: String = r.get(14);
            let status_str: String = r.get(15);
            let created_at_str: String = r.get(16);

            SignedOrder {
                id: Uuid::parse_str(&id_str).unwrap_or_default(),
                market_id: Uuid::parse_str(&mid_str).unwrap_or_default(),
                token_id,
                maker,
                taker,
                maker_amount,
                taker_amount,
                side: super::model::OrderSide::from(side_str),
                price_bps,
                quantity,
                filled_quantity,
                fee_rate_bps,
                nonce,
                expiration,
                signature,
                status: super::model::OrderStatus::from(status_str),
                created_at: DateTime::parse_from_rfc3339(&created_at_str)
                    .map(|dt| dt.with_timezone(&Utc))
                    .unwrap_or_else(|_| Utc::now()),
            }
        }))
    }

    pub async fn update_order_fill(
        &self,
        id: &Uuid,
        filled_quantity: i64,
        status: super::model::OrderStatus,
    ) -> Result<(), AppError> {
        let id_str = id.to_string();
        let status_str = status.to_string();

        sqlx::query(
            r#"
            UPDATE prediction_orders
            SET filled_quantity = ?, status = ?
            WHERE id = ?
            "#,
        )
        .bind(filled_quantity)
        .bind(status_str)
        .bind(id_str)
        .execute(&self.pool)
        .await
        .map_err(AppError::Database)?;

        Ok(())
    }

    pub async fn get_market_group_by_id(
        &self,
        group_id: &Uuid,
    ) -> Result<Option<(MarketGroup, Vec<MarketGroupCandidate>)>, AppError> {
        let gid_str = group_id.to_string();
        let group_row = sqlx::query_as::<_, (
            String, String, String, String, String, String, Option<String>, String
        )>(
            r#"
            SELECT id, market_id, title, category, description, status, resolved_candidate_id, created_at
            FROM prediction_market_groups
            WHERE id = ?
            "#,
        )
        .bind(&gid_str)
        .fetch_optional(&self.pool)
        .await
        .map_err(AppError::Database)?;

        let Some(gr) = group_row else {
            return Ok(None);
        };

        let cand_rows =
            sqlx::query_as::<_, (String, String, String, String, String, String, String)>(
                r#"
            SELECT id, market_group_id, name, question_id, condition_id, yes_token_id, no_token_id
            FROM prediction_market_group_candidates
            WHERE market_group_id = ?
            "#,
            )
            .bind(&gid_str)
            .fetch_all(&self.pool)
            .await
            .map_err(AppError::Database)?;

        let candidates: Vec<MarketGroupCandidate> = cand_rows
            .into_iter()
            .map(|cr| MarketGroupCandidate {
                id: Uuid::parse_str(&cr.0).unwrap_or_default(),
                market_group_id: *group_id,
                name: cr.2,
                question_id: cr.3,
                condition_id: cr.4,
                yes_token_id: cr.5,
                no_token_id: cr.6,
            })
            .collect();

        let group = MarketGroup {
            id: *group_id,
            market_id: gr.1,
            title: gr.2,
            category: gr.3,
            description: gr.4,
            status: MarketStatus::from(gr.5),
            resolved_candidate_id: gr.6.and_then(|s| Uuid::parse_str(&s).ok()),
            created_at: DateTime::parse_from_rfc3339(&gr.7)
                .map(|dt| dt.with_timezone(&Utc))
                .unwrap_or_else(|_| Utc::now()),
        };

        Ok(Some((group, candidates)))
    }

    pub async fn resolve_market_group(
        &self,
        group_id: &Uuid,
        winning_candidate_id: &Uuid,
    ) -> Result<(), AppError> {
        let gid_str = group_id.to_string();
        let cid_str = winning_candidate_id.to_string();

        sqlx::query(
            r#"
            UPDATE prediction_market_groups
            SET status = 'RESOLVED', resolved_candidate_id = ?
            WHERE id = ?
            "#,
        )
        .bind(cid_str)
        .bind(gid_str)
        .execute(&self.pool)
        .await
        .map_err(AppError::Database)?;

        Ok(())
    }

    pub async fn cancel_open_orders_for_tokens(&self, token_ids: &[&str]) -> Result<(), AppError> {
        for &tid in token_ids {
            sqlx::query(
                r#"
                UPDATE prediction_orders
                SET status = 'CANCELLED'
                WHERE token_id = ? AND status IN ('OPEN', 'PARTIALLY_FILLED')
                "#,
            )
            .bind(tid)
            .execute(&self.pool)
            .await
            .map_err(AppError::Database)?;
        }
        Ok(())
    }

    pub async fn cancel_open_orders_for_market(&self, market_id: &Uuid) -> Result<(), AppError> {
        let mid_str = market_id.to_string();
        sqlx::query(
            r#"
            UPDATE prediction_orders
            SET status = 'CANCELLED'
            WHERE market_id = ? AND status IN ('OPEN', 'PARTIALLY_FILLED')
            "#,
        )
        .bind(mid_str)
        .execute(&self.pool)
        .await
        .map_err(AppError::Database)?;

        Ok(())
    }

    pub async fn is_market_or_token_open(
        &self,
        market_id: &str,
        token_id: &str,
    ) -> Result<bool, AppError> {
        // 1. Check binary prediction markets
        let binary_status = sqlx::query_scalar::<_, String>(
            r#"
            SELECT status FROM prediction_markets
            WHERE id = ? OR yes_token_id = ? OR no_token_id = ?
            LIMIT 1
            "#,
        )
        .bind(market_id)
        .bind(token_id)
        .bind(token_id)
        .fetch_optional(&self.pool)
        .await
        .map_err(AppError::Database)?;

        if let Some(status) = binary_status {
            return Ok(status == "OPEN");
        }

        // 2. Check categorical market groups
        let group_status = sqlx::query_scalar::<_, String>(
            r#"
            SELECT g.status FROM prediction_market_groups g
            LEFT JOIN prediction_market_group_candidates c ON g.id = c.market_group_id
            WHERE g.id = ? OR c.yes_token_id = ? OR c.no_token_id = ?
            LIMIT 1
            "#,
        )
        .bind(market_id)
        .bind(token_id)
        .bind(token_id)
        .fetch_optional(&self.pool)
        .await
        .map_err(AppError::Database)?;

        if let Some(status) = group_status {
            return Ok(status == "OPEN");
        }

        Ok(true)
    }

    pub async fn get_token_link(
        &self,
        token_id: &str,
    ) -> Result<Option<(String, String, String, bool)>, AppError> {
        // 1. Check binary prediction markets
        let binary_row = sqlx::query_as::<_, (String, String, String)>(
            r#"
            SELECT yes_token_id, no_token_id, condition_id
            FROM prediction_markets
            WHERE yes_token_id = ? OR no_token_id = ?
            LIMIT 1
            "#,
        )
        .bind(token_id)
        .bind(token_id)
        .fetch_optional(&self.pool)
        .await
        .map_err(AppError::Database)?;

        if let Some((yes_id, no_id, cond_id)) = binary_row {
            let is_yes = yes_id == token_id;
            return Ok(Some((yes_id, no_id, cond_id, is_yes)));
        }

        // 2. Check categorical market group candidates
        let candidate_row = sqlx::query_as::<_, (String, String, String)>(
            r#"
            SELECT yes_token_id, no_token_id, condition_id
            FROM prediction_market_group_candidates
            WHERE yes_token_id = ? OR no_token_id = ?
            LIMIT 1
            "#,
        )
        .bind(token_id)
        .bind(token_id)
        .fetch_optional(&self.pool)
        .await
        .map_err(AppError::Database)?;

        if let Some((yes_id, no_id, cond_id)) = candidate_row {
            let is_yes = yes_id == token_id;
            return Ok(Some((yes_id, no_id, cond_id, is_yes)));
        }

        Ok(None)
    }
}

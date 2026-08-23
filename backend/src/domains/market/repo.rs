use super::dto::{CandlePoint, PriceLevel};
use crate::domains::order::model::{OrderSide, Trade};
use crate::error::AppError;
use crate::platform::database::DbPool;
use sqlx::Row;
use std::str::FromStr;

#[derive(Clone)]
pub struct MarketRepository {
    pool: DbPool,
}

impl MarketRepository {
    pub fn new(pool: DbPool) -> Self {
        Self { pool }
    }

    pub async fn get_bids_depth(&self, symbol: &str) -> Result<Vec<PriceLevel>, AppError> {
        let rows = sqlx::query(
            r#"
            SELECT price, 
                   SUM(remaining_quantity) as total_qty, 
                   COUNT(*) as order_cnt
            FROM orders
            WHERE symbol = ? 
              AND side = 'BUY' 
              AND status IN ('OPEN', 'PARTIALLY_FILLED')
            GROUP BY price
            ORDER BY price DESC
            "#,
        )
        .bind(symbol)
        .fetch_all(&self.pool)
        .await?;

        let mut levels = Vec::with_capacity(rows.len());
        for row in rows {
            levels.push(PriceLevel {
                price: row.get("price"),
                quantity: row.get("total_qty"),
                order_count: row.get("order_cnt"),
            });
        }

        Ok(levels)
    }

    pub async fn get_asks_depth(&self, symbol: &str) -> Result<Vec<PriceLevel>, AppError> {
        let rows = sqlx::query(
            r#"
            SELECT price, 
                   SUM(remaining_quantity) as total_qty, 
                   COUNT(*) as order_cnt
            FROM orders
            WHERE symbol = ? 
              AND side = 'SELL' 
              AND status IN ('OPEN', 'PARTIALLY_FILLED')
            GROUP BY price
            ORDER BY price ASC
            "#,
        )
        .bind(symbol)
        .fetch_all(&self.pool)
        .await?;

        let mut levels = Vec::with_capacity(rows.len());
        for row in rows {
            levels.push(PriceLevel {
                price: row.get("price"),
                quantity: row.get("total_qty"),
                order_count: row.get("order_cnt"),
            });
        }

        Ok(levels)
    }

    pub async fn get_recent_trades(
        &self,
        symbol: &str,
        limit: i64,
    ) -> Result<Vec<Trade>, AppError> {
        let rows = sqlx::query(
            r#"
            SELECT id, symbol, buy_order_id, sell_order_id, buyer_user_id, seller_user_id, price, quantity, taker_side, created_at
            FROM trades
            WHERE symbol = ?
            ORDER BY created_at DESC
            LIMIT ?
            "#,
        )
        .bind(symbol)
        .bind(limit)
        .fetch_all(&self.pool)
        .await?;

        let mut trades = Vec::with_capacity(rows.len());
        for row in rows {
            let side_str: String = row.get("taker_side");
            let taker_side = OrderSide::from_str(&side_str)
                .map_err(|e| AppError::Internal(format!("Invalid taker_side: {}", e)))?;

            trades.push(Trade {
                id: row.get("id"),
                symbol: row.get("symbol"),
                buy_order_id: row.get("buy_order_id"),
                sell_order_id: row.get("sell_order_id"),
                buyer_user_id: row.get("buyer_user_id"),
                seller_user_id: row.get("seller_user_id"),
                price: row.get("price"),
                quantity: row.get("quantity"),
                taker_side,
                created_at: row.get("created_at"),
            });
        }

        Ok(trades)
    }

    pub async fn get_candles(
        &self,
        symbol: &str,
        resolution: &str,
        start_ts: i64,
        end_ts: i64,
    ) -> Result<Vec<CandlePoint>, AppError> {
        let rows = sqlx::query(
            r#"
            SELECT bucket_time, open, high, low, close, volume
            FROM candles
            WHERE symbol = ?
              AND resolution = ?
              AND bucket_time >= ?
              AND bucket_time <= ?
            ORDER BY bucket_time ASC
            "#,
        )
        .bind(symbol)
        .bind(resolution)
        .bind(start_ts)
        .bind(end_ts)
        .fetch_all(&self.pool)
        .await?;

        let mut candles = Vec::with_capacity(rows.len());
        for row in rows {
            let open_cents: i64 = row.get("open");
            let high_cents: i64 = row.get("high");
            let low_cents: i64 = row.get("low");
            let close_cents: i64 = row.get("close");
            let volume: i64 = row.get("volume");
            let time: i64 = row.get("bucket_time");

            candles.push(CandlePoint {
                time,
                open: open_cents as f64 / 100.0,
                high: high_cents as f64 / 100.0,
                low: low_cents as f64 / 100.0,
                close: close_cents as f64 / 100.0,
                volume,
            });
        }

        Ok(candles)
    }

    pub async fn get_trades_in_range(
        &self,
        symbol: &str,
        start_ms: i64,
        end_ms: i64,
    ) -> Result<Vec<Trade>, AppError> {
        let rows = sqlx::query(
            r#"
            SELECT id, symbol, buy_order_id, sell_order_id, buyer_user_id, seller_user_id, price, quantity, taker_side, created_at
            FROM trades
            WHERE symbol = ?
              AND created_at >= ?
              AND created_at <= ?
            ORDER BY created_at ASC
            "#,
        )
        .bind(symbol)
        .bind(start_ms)
        .bind(end_ms)
        .fetch_all(&self.pool)
        .await?;

        let mut trades = Vec::with_capacity(rows.len());
        for row in rows {
            let side_str: String = row.get("taker_side");
            let taker_side = OrderSide::from_str(&side_str)
                .map_err(|e| AppError::Internal(format!("Invalid taker_side: {}", e)))?;

            trades.push(Trade {
                id: row.get("id"),
                symbol: row.get("symbol"),
                buy_order_id: row.get("buy_order_id"),
                sell_order_id: row.get("sell_order_id"),
                buyer_user_id: row.get("buyer_user_id"),
                seller_user_id: row.get("seller_user_id"),
                price: row.get("price"),
                quantity: row.get("quantity"),
                taker_side,
                created_at: row.get("created_at"),
            });
        }

        Ok(trades)
    }

    pub async fn check_health(&self) -> Result<(), AppError> {
        sqlx::query("SELECT 1").execute(&self.pool).await?;
        Ok(())
    }
}

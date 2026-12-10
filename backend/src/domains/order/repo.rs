use super::model::{
    Order, OrderSide, OrderStatus, OrderType, Position, PositionHistory, PositionSide, Trade,
};
use crate::error::AppError;
use crate::platform::database::DbPool;
use sqlx::{Row, Sqlite, Transaction};
use std::str::FromStr;
use uuid::Uuid;

#[derive(Clone)]
pub struct OrderRepository {
    pool: DbPool,
}

impl OrderRepository {
    pub fn new(pool: DbPool) -> Self {
        Self { pool }
    }

    /// Begin a transaction with IMMEDIATE isolation to lock write access immediately.
    pub async fn begin_immediate_tx(&self) -> Result<Transaction<'static, Sqlite>, AppError> {
        let mut tx = self.pool.begin().await?;
        sqlx::query("BEGIN IMMEDIATE").execute(&mut *tx).await.ok(); // if not already immediate
        Ok(tx)
    }

    pub async fn get_order_by_id(&self, id: &str) -> Result<Option<Order>, AppError> {
        let row = sqlx::query(
            r#"
            SELECT id, user_id, symbol, side, order_type, price, quantity, 
                   filled_quantity, remaining_quantity, status, created_at, updated_at
            FROM orders
            WHERE id = ?
            "#,
        )
        .bind(id)
        .fetch_optional(&self.pool)
        .await?;

        match row {
            Some(r) => Ok(Some(self.row_to_order(&r)?)),
            None => Ok(None),
        }
    }

    pub async fn find_eligible_resting_orders(
        &self,
        tx: &mut Transaction<'static, Sqlite>,
        symbol: &str,
        taker_side: OrderSide,
        taker_price: i64,
    ) -> Result<Vec<Order>, AppError> {
        let (resting_side, price_clause, order_by) = match taker_side {
            OrderSide::Buy => (
                "SELL",
                "(price <= ? OR order_type = 'MARKET')",
                "ORDER BY (CASE WHEN order_type = 'MARKET' THEN 0 ELSE 1 END) ASC, price ASC, created_at ASC",
            ),
            OrderSide::Sell => (
                "BUY",
                "(price >= ? OR order_type = 'MARKET')",
                "ORDER BY (CASE WHEN order_type = 'MARKET' THEN 0 ELSE 1 END) ASC, price DESC, created_at ASC",
            ),
        };

        let sql = format!(
            r#"
            SELECT id, user_id, symbol, side, order_type, price, quantity, 
                   filled_quantity, remaining_quantity, status, created_at, updated_at
            FROM orders
            WHERE symbol = ? 
              AND side = ? 
              AND status IN ('OPEN', 'PARTIALLY_FILLED') 
              AND {}
            {}
            "#,
            price_clause, order_by
        );

        let rows = sqlx::query(&sql)
            .bind(symbol)
            .bind(resting_side)
            .bind(taker_price)
            .fetch_all(&mut **tx)
            .await?;

        let mut orders = Vec::with_capacity(rows.len());
        for row in rows {
            orders.push(self.row_to_order(&row)?);
        }

        Ok(orders)
    }

    pub async fn insert_order(
        &self,
        tx: &mut Transaction<'static, Sqlite>,
        order: &Order,
    ) -> Result<(), AppError> {
        sqlx::query(
            r#"
            INSERT INTO orders (
                id, user_id, symbol, side, order_type, price, quantity, 
                filled_quantity, remaining_quantity, status, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            "#,
        )
        .bind(&order.id)
        .bind(&order.user_id)
        .bind(&order.symbol)
        .bind(order.side.to_string())
        .bind(order.order_type.to_string())
        .bind(order.price)
        .bind(order.quantity)
        .bind(order.filled_quantity)
        .bind(order.remaining_quantity)
        .bind(order.status.to_string())
        .bind(order.created_at)
        .bind(order.updated_at)
        .execute(&mut **tx)
        .await?;

        Ok(())
    }

    pub async fn update_order(
        &self,
        tx: &mut Transaction<'static, Sqlite>,
        order: &Order,
    ) -> Result<(), AppError> {
        sqlx::query(
            r#"
            UPDATE orders
            SET filled_quantity = ?,
                remaining_quantity = ?,
                status = ?,
                updated_at = ?
            WHERE id = ?
            "#,
        )
        .bind(order.filled_quantity)
        .bind(order.remaining_quantity)
        .bind(order.status.to_string())
        .bind(order.updated_at)
        .bind(&order.id)
        .execute(&mut **tx)
        .await?;

        Ok(())
    }

    pub const SUPPORTED_RESOLUTIONS: &[(&str, i64)] = &[
        ("1s", 1),
        ("5s", 5),
        ("1m", 60),
        ("5m", 300),
        ("15m", 900),
        ("1h", 3600),
        ("1d", 86400),
    ];

    pub async fn insert_trades(
        &self,
        tx: &mut Transaction<'static, Sqlite>,
        trades: &[Trade],
    ) -> Result<(), AppError> {
        for trade in trades {
            sqlx::query(
                r#"
                INSERT INTO trades (
                    id, symbol, buy_order_id, sell_order_id, buyer_user_id, seller_user_id, price, quantity, taker_side, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                "#,
            )
            .bind(&trade.id)
            .bind(&trade.symbol)
            .bind(&trade.buy_order_id)
            .bind(&trade.sell_order_id)
            .bind(&trade.buyer_user_id)
            .bind(&trade.seller_user_id)
            .bind(trade.price)
            .bind(trade.quantity)
            .bind(trade.taker_side.to_string())
            .bind(trade.created_at)
            .execute(&mut **tx)
            .await?;

            let trade_sec = trade.created_at / 1000;
            for (resolution, interval_secs) in Self::SUPPORTED_RESOLUTIONS {
                let bucket_time = (trade_sec / interval_secs) * interval_secs;
                sqlx::query(
                    r#"
                    INSERT INTO candles (symbol, resolution, bucket_time, open, high, low, close, volume)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(symbol, resolution, bucket_time) DO UPDATE SET
                        high = MAX(candles.high, excluded.high),
                        low = MIN(candles.low, excluded.low),
                        close = excluded.close,
                        volume = candles.volume + excluded.volume
                    "#,
                )
                .bind(&trade.symbol)
                .bind(resolution)
                .bind(bucket_time)
                .bind(trade.price)
                .bind(trade.price)
                .bind(trade.price)
                .bind(trade.price)
                .bind(trade.quantity)
                .execute(&mut **tx)
                .await?;
            }
        }

        Ok(())
    }

    pub async fn cancel_order_in_tx(
        &self,
        tx: &mut Transaction<'static, Sqlite>,
        id: &str,
        now: i64,
    ) -> Result<Option<Order>, AppError> {
        let row = sqlx::query(
            r#"
            SELECT id, user_id, symbol, side, order_type, price, quantity, 
                   filled_quantity, remaining_quantity, status, created_at, updated_at
            FROM orders
            WHERE id = ?
            "#,
        )
        .bind(id)
        .fetch_optional(&mut **tx)
        .await?;

        let Some(r) = row else {
            return Ok(None);
        };

        let mut order = self.row_to_order(&r)?;

        match order.status {
            OrderStatus::Open | OrderStatus::PartiallyFilled => {
                order.status = OrderStatus::Cancelled;
                order.updated_at = now;

                sqlx::query(
                    r#"
                    UPDATE orders
                    SET status = 'CANCELLED', updated_at = ?
                    WHERE id = ?
                    "#,
                )
                .bind(now)
                .bind(id)
                .execute(&mut **tx)
                .await?;

                Ok(Some(order))
            }
            OrderStatus::Filled => Err(AppError::Conflict(
                "Cannot cancel an already filled order".to_string(),
            )),
            OrderStatus::Cancelled => {
                Err(AppError::Conflict("Order is already cancelled".to_string()))
            }
        }
    }

    pub async fn find_eligible_resting_orders_market(
        &self,
        tx: &mut Transaction<'static, Sqlite>,
        symbol: &str,
        taker_side: OrderSide,
    ) -> Result<Vec<Order>, AppError> {
        let (resting_side, order_by) = match taker_side {
            OrderSide::Buy => ("SELL", "ORDER BY (CASE WHEN order_type = 'MARKET' THEN 0 ELSE 1 END) ASC, price ASC, created_at ASC"),
            OrderSide::Sell => ("BUY", "ORDER BY (CASE WHEN order_type = 'MARKET' THEN 0 ELSE 1 END) ASC, price DESC, created_at ASC"),
        };

        let sql = format!(
            r#"
            SELECT id, user_id, symbol, side, order_type, price, quantity, 
                   filled_quantity, remaining_quantity, status, created_at, updated_at
            FROM orders
            WHERE symbol = ? 
              AND side = ? 
              AND status IN ('OPEN', 'PARTIALLY_FILLED') 
            {}
            "#,
            order_by
        );

        let rows = sqlx::query(&sql)
            .bind(symbol)
            .bind(resting_side)
            .fetch_all(&mut **tx)
            .await?;

        let mut orders = Vec::with_capacity(rows.len());
        for row in rows {
            orders.push(self.row_to_order(&row)?);
        }

        Ok(orders)
    }

    pub async fn cancel_all_orders_in_tx(
        &self,
        tx: &mut Transaction<'static, Sqlite>,
        user_id: &str,
        symbol: Option<&str>,
        now: i64,
    ) -> Result<Vec<Order>, AppError> {
        let mut query = String::from(
            r#"
            SELECT id, user_id, symbol, side, order_type, price, quantity, 
                   filled_quantity, remaining_quantity, status, created_at, updated_at
            FROM orders
            WHERE user_id = ? AND status IN ('OPEN', 'PARTIALLY_FILLED')
            "#,
        );

        if symbol.is_some() {
            query.push_str(" AND symbol = ?");
        }

        let mut q = sqlx::query(&query).bind(user_id);
        if let Some(sym) = symbol {
            q = q.bind(sym);
        }

        let rows = q.fetch_all(&mut **tx).await?;
        let mut cancelled_orders = Vec::with_capacity(rows.len());

        for row in rows {
            let mut order = self.row_to_order(&row)?;
            order.status = OrderStatus::Cancelled;
            order.updated_at = now;
            cancelled_orders.push(order);
        }

        if !cancelled_orders.is_empty() {
            let mut update_query = String::from(
                r#"
                UPDATE orders
                SET status = 'CANCELLED', updated_at = ?
                WHERE user_id = ? AND status IN ('OPEN', 'PARTIALLY_FILLED')
                "#,
            );
            if symbol.is_some() {
                update_query.push_str(" AND symbol = ?");
            }

            let mut uq = sqlx::query(&update_query).bind(now).bind(user_id);
            if let Some(sym) = symbol {
                uq = uq.bind(sym);
            }

            uq.execute(&mut **tx).await?;
        }

        Ok(cancelled_orders)
    }

    pub async fn get_orders_by_user(
        &self,
        user_id: &str,
        status: Option<OrderStatus>,
        symbol: Option<&str>,
        limit: i64,
    ) -> Result<Vec<Order>, AppError> {
        let mut query = String::from(
            r#"
            SELECT id, user_id, symbol, side, order_type, price, quantity, 
                   filled_quantity, remaining_quantity, status, created_at, updated_at
            FROM orders
            WHERE user_id = ?
            "#,
        );

        if status.is_some() {
            query.push_str(" AND status = ?");
        }
        if symbol.is_some() {
            query.push_str(" AND symbol = ?");
        }
        query.push_str(" ORDER BY created_at DESC LIMIT ?");

        let mut q = sqlx::query(&query).bind(user_id);
        if let Some(st) = status {
            q = q.bind(st.to_string());
        }
        if let Some(sym) = symbol {
            q = q.bind(sym);
        }
        q = q.bind(limit);

        let rows = q.fetch_all(&self.pool).await?;
        let mut orders = Vec::with_capacity(rows.len());
        for row in rows {
            orders.push(self.row_to_order(&row)?);
        }
        Ok(orders)
    }

    pub async fn get_open_orders_by_user(
        &self,
        user_id: &str,
        symbol: Option<&str>,
        limit: i64,
    ) -> Result<Vec<Order>, AppError> {
        let mut query = String::from(
            r#"
            SELECT id, user_id, symbol, side, order_type, price, quantity, 
                   filled_quantity, remaining_quantity, status, created_at, updated_at
            FROM orders
            WHERE user_id = ? AND status IN ('OPEN', 'PARTIALLY_FILLED')
            "#,
        );

        if symbol.is_some() {
            query.push_str(" AND symbol = ?");
        }
        query.push_str(" ORDER BY created_at DESC LIMIT ?");

        let mut q = sqlx::query(&query).bind(user_id);
        if let Some(sym) = symbol {
            q = q.bind(sym);
        }
        q = q.bind(limit);

        let rows = q.fetch_all(&self.pool).await?;
        let mut orders = Vec::with_capacity(rows.len());
        for row in rows {
            orders.push(self.row_to_order(&row)?);
        }
        Ok(orders)
    }

    pub async fn get_trades_by_user(
        &self,
        user_id: &str,
        symbol: Option<&str>,
        limit: i64,
    ) -> Result<Vec<Trade>, AppError> {
        let mut query = String::from(
            r#"
            SELECT id, symbol, buy_order_id, sell_order_id, buyer_user_id, seller_user_id, 
                   price, quantity, taker_side, created_at
            FROM trades
            WHERE (buyer_user_id = ? OR seller_user_id = ?)
            "#,
        );

        if symbol.is_some() {
            query.push_str(" AND symbol = ?");
        }
        query.push_str(" ORDER BY created_at DESC LIMIT ?");

        let mut q = sqlx::query(&query).bind(user_id).bind(user_id);
        if let Some(sym) = symbol {
            q = q.bind(sym);
        }
        q = q.bind(limit);

        let rows = q.fetch_all(&self.pool).await?;
        let mut trades = Vec::with_capacity(rows.len());
        for row in rows {
            trades.push(self.row_to_trade(&row)?);
        }
        Ok(trades)
    }

    pub async fn get_all_user_trades(
        &self,
        user_id: &str,
        symbol: Option<&str>,
    ) -> Result<Vec<Trade>, AppError> {
        let mut query = String::from(
            r#"
            SELECT id, symbol, buy_order_id, sell_order_id, buyer_user_id, seller_user_id, 
                   price, quantity, taker_side, created_at
            FROM trades
            WHERE (buyer_user_id = ? OR seller_user_id = ?)
            "#,
        );

        if symbol.is_some() {
            query.push_str(" AND symbol = ?");
        }
        query.push_str(" ORDER BY created_at ASC");

        let mut q = sqlx::query(&query).bind(user_id).bind(user_id);
        if let Some(sym) = symbol {
            q = q.bind(sym);
        }

        let rows = q.fetch_all(&self.pool).await?;
        let mut trades = Vec::with_capacity(rows.len());
        for row in rows {
            trades.push(self.row_to_trade(&row)?);
        }
        Ok(trades)
    }

    pub async fn get_position_in_tx(
        &self,
        tx: &mut Transaction<'static, Sqlite>,
        user_id: &str,
        symbol: &str,
    ) -> Result<Option<Position>, AppError> {
        let row = sqlx::query(
            r#"
            SELECT id, user_id, symbol, side, quantity, entry_price, realized_pnl, closed_quantity, total_exit_value, created_at, updated_at
            FROM positions
            WHERE user_id = ? AND symbol = ?
            "#,
        )
        .bind(user_id)
        .bind(symbol)
        .fetch_optional(&mut **tx)
        .await?;

        match row {
            Some(r) => Ok(Some(self.row_to_position(&r)?)),
            None => Ok(None),
        }
    }

    pub async fn upsert_position_in_tx(
        &self,
        tx: &mut Transaction<'static, Sqlite>,
        position: &Position,
    ) -> Result<(), AppError> {
        sqlx::query(
            r#"
            INSERT INTO positions (
                id, user_id, symbol, side, quantity, entry_price, realized_pnl, closed_quantity, total_exit_value, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id, symbol) DO UPDATE SET
                side = excluded.side,
                quantity = excluded.quantity,
                entry_price = excluded.entry_price,
                realized_pnl = excluded.realized_pnl,
                closed_quantity = excluded.closed_quantity,
                total_exit_value = excluded.total_exit_value,
                updated_at = excluded.updated_at
            "#,
        )
        .bind(&position.id)
        .bind(&position.user_id)
        .bind(&position.symbol)
        .bind(position.side.to_string())
        .bind(position.quantity)
        .bind(position.entry_price)
        .bind(position.realized_pnl)
        .bind(position.closed_quantity)
        .bind(position.total_exit_value)
        .bind(position.created_at)
        .bind(position.updated_at)
        .execute(&mut **tx)
        .await?;

        Ok(())
    }

    pub async fn delete_position_in_tx(
        &self,
        tx: &mut Transaction<'static, Sqlite>,
        user_id: &str,
        symbol: &str,
    ) -> Result<(), AppError> {
        sqlx::query("DELETE FROM positions WHERE user_id = ? AND symbol = ?")
            .bind(user_id)
            .bind(symbol)
            .execute(&mut **tx)
            .await?;
        Ok(())
    }

    pub async fn insert_position_history_in_tx(
        &self,
        tx: &mut Transaction<'static, Sqlite>,
        history: &PositionHistory,
    ) -> Result<(), AppError> {
        sqlx::query(
            r#"
            INSERT INTO position_history (
                id, user_id, symbol, side, quantity, entry_price, exit_price, realized_pnl, created_at, closed_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            "#,
        )
        .bind(&history.id)
        .bind(&history.user_id)
        .bind(&history.symbol)
        .bind(history.side.to_string())
        .bind(history.quantity)
        .bind(history.entry_price)
        .bind(history.exit_price)
        .bind(history.realized_pnl)
        .bind(history.created_at)
        .bind(history.closed_at)
        .execute(&mut **tx)
        .await?;

        Ok(())
    }

    pub async fn get_user_positions(&self, user_id: &str) -> Result<Vec<Position>, AppError> {
        let rows = sqlx::query(
            r#"
            SELECT id, user_id, symbol, side, quantity, entry_price, realized_pnl, closed_quantity, total_exit_value, created_at, updated_at
            FROM positions
            WHERE user_id = ?
            ORDER BY symbol ASC
            "#,
        )
        .bind(user_id)
        .fetch_all(&self.pool)
        .await?;

        let mut positions = Vec::with_capacity(rows.len());
        for row in rows {
            positions.push(self.row_to_position(&row)?);
        }
        Ok(positions)
    }

    pub async fn get_user_position_history(
        &self,
        user_id: &str,
        symbol: Option<&str>,
        limit: i64,
    ) -> Result<Vec<PositionHistory>, AppError> {
        let mut query = String::from(
            r#"
            SELECT id, user_id, symbol, side, quantity, entry_price, exit_price, realized_pnl, created_at, closed_at
            FROM position_history
            WHERE user_id = ?
            "#,
        );

        if symbol.is_some() {
            query.push_str(" AND symbol = ?");
        }
        query.push_str(" ORDER BY closed_at DESC LIMIT ?");

        let mut q = sqlx::query(&query).bind(user_id);
        if let Some(sym) = symbol {
            q = q.bind(sym);
        }
        q = q.bind(limit);

        let rows = q.fetch_all(&self.pool).await?;
        let mut history = Vec::with_capacity(rows.len());
        for row in rows {
            history.push(self.row_to_position_history(&row)?);
        }
        Ok(history)
    }

    /// Atomically applies a trade execution to both buyer and seller positions.
    pub async fn apply_trade_to_positions_in_tx(
        &self,
        tx: &mut Transaction<'static, Sqlite>,
        trade: &Trade,
    ) -> Result<(), AppError> {
        // Apply BUY to buyer
        self.apply_trade_side_in_tx(
            tx,
            &trade.buyer_user_id,
            &trade.symbol,
            OrderSide::Buy,
            trade.quantity,
            trade.price,
            trade.created_at,
        )
        .await?;

        // Apply SELL to seller
        self.apply_trade_side_in_tx(
            tx,
            &trade.seller_user_id,
            &trade.symbol,
            OrderSide::Sell,
            trade.quantity,
            trade.price,
            trade.created_at,
        )
        .await?;

        Ok(())
    }

    // Kept: a private helper whose arguments are one trade leg; a struct would be a refactor beyond lint fixes.
    #[allow(clippy::too_many_arguments)]
    async fn apply_trade_side_in_tx(
        &self,
        tx: &mut Transaction<'static, Sqlite>,
        user_id: &str,
        symbol: &str,
        side: OrderSide,
        qty: i64,
        price: i64,
        now: i64,
    ) -> Result<(), AppError> {
        let existing = self.get_position_in_tx(tx, user_id, symbol).await?;

        match existing {
            None => {
                let pos_side = match side {
                    OrderSide::Buy => PositionSide::Long,
                    OrderSide::Sell => PositionSide::Short,
                };

                let pos = Position {
                    id: Uuid::new_v4().to_string(),
                    user_id: user_id.to_string(),
                    symbol: symbol.to_string(),
                    side: pos_side,
                    quantity: qty,
                    entry_price: price,
                    realized_pnl: 0,
                    closed_quantity: 0,
                    total_exit_value: 0,
                    created_at: now,
                    updated_at: now,
                };
                self.upsert_position_in_tx(tx, &pos).await?;
            }
            Some(mut pos) => {
                match (pos.side, side) {
                    (PositionSide::Long, OrderSide::Buy) => {
                        // Adding to Long position -> compute new weighted average entry price
                        let total_cost = (pos.quantity * pos.entry_price) + (qty * price);
                        pos.quantity += qty;
                        pos.entry_price = total_cost / pos.quantity;
                        pos.updated_at = now;
                        self.upsert_position_in_tx(tx, &pos).await?;
                    }
                    (PositionSide::Long, OrderSide::Sell) => {
                        // Closing / reducing / flipping Long position
                        let close_qty = pos.quantity.min(qty);
                        let trade_pnl = close_qty * (price - pos.entry_price);

                        if qty < pos.quantity {
                            // Partial close: accumulate metrics into open position, no history row yet
                            pos.quantity -= close_qty;
                            pos.closed_quantity += close_qty;
                            pos.total_exit_value += close_qty * price;
                            pos.realized_pnl += trade_pnl;
                            pos.updated_at = now;
                            self.upsert_position_in_tx(tx, &pos).await?;
                        } else if qty == pos.quantity {
                            // Exact full close: single consolidated PositionHistory entry
                            let final_closed_qty = pos.closed_quantity + close_qty;
                            let final_exit_value = pos.total_exit_value + (close_qty * price);
                            let final_realized_pnl = pos.realized_pnl + trade_pnl;
                            let avg_exit_price = if final_closed_qty > 0 {
                                final_exit_value / final_closed_qty
                            } else {
                                price
                            };

                            let history = PositionHistory {
                                id: Uuid::new_v4().to_string(),
                                user_id: user_id.to_string(),
                                symbol: symbol.to_string(),
                                side: PositionSide::Long,
                                quantity: final_closed_qty,
                                entry_price: pos.entry_price,
                                exit_price: avg_exit_price,
                                realized_pnl: final_realized_pnl,
                                created_at: pos.created_at,
                                closed_at: now,
                            };
                            self.insert_position_history_in_tx(tx, &history).await?;
                            self.delete_position_in_tx(tx, user_id, symbol).await?;
                        } else {
                            // Flipped to Short: record history for closed Long position, open new Short position
                            let final_closed_qty = pos.closed_quantity + close_qty;
                            let final_exit_value = pos.total_exit_value + (close_qty * price);
                            let final_realized_pnl = pos.realized_pnl + trade_pnl;
                            let avg_exit_price = if final_closed_qty > 0 {
                                final_exit_value / final_closed_qty
                            } else {
                                price
                            };

                            let history = PositionHistory {
                                id: Uuid::new_v4().to_string(),
                                user_id: user_id.to_string(),
                                symbol: symbol.to_string(),
                                side: PositionSide::Long,
                                quantity: final_closed_qty,
                                entry_price: pos.entry_price,
                                exit_price: avg_exit_price,
                                realized_pnl: final_realized_pnl,
                                created_at: pos.created_at,
                                closed_at: now,
                            };
                            self.insert_position_history_in_tx(tx, &history).await?;

                            let remaining_short_qty = qty - pos.quantity;
                            pos.id = Uuid::new_v4().to_string();
                            pos.side = PositionSide::Short;
                            pos.quantity = remaining_short_qty;
                            pos.entry_price = price;
                            pos.realized_pnl = 0;
                            pos.closed_quantity = 0;
                            pos.total_exit_value = 0;
                            pos.created_at = now;
                            pos.updated_at = now;
                            self.upsert_position_in_tx(tx, &pos).await?;
                        }
                    }
                    (PositionSide::Short, OrderSide::Sell) => {
                        // Adding to Short position -> compute new weighted average entry price
                        let total_cost = (pos.quantity * pos.entry_price) + (qty * price);
                        pos.quantity += qty;
                        pos.entry_price = total_cost / pos.quantity;
                        pos.updated_at = now;
                        self.upsert_position_in_tx(tx, &pos).await?;
                    }
                    (PositionSide::Short, OrderSide::Buy) => {
                        // Closing / reducing / flipping Short position
                        let close_qty = pos.quantity.min(qty);
                        let trade_pnl = close_qty * (pos.entry_price - price);

                        if qty < pos.quantity {
                            // Partial close: accumulate metrics into open position, no history row yet
                            pos.quantity -= close_qty;
                            pos.closed_quantity += close_qty;
                            pos.total_exit_value += close_qty * price;
                            pos.realized_pnl += trade_pnl;
                            pos.updated_at = now;
                            self.upsert_position_in_tx(tx, &pos).await?;
                        } else if qty == pos.quantity {
                            // Exact full close: single consolidated PositionHistory entry
                            let final_closed_qty = pos.closed_quantity + close_qty;
                            let final_exit_value = pos.total_exit_value + (close_qty * price);
                            let final_realized_pnl = pos.realized_pnl + trade_pnl;
                            let avg_exit_price = if final_closed_qty > 0 {
                                final_exit_value / final_closed_qty
                            } else {
                                price
                            };

                            let history = PositionHistory {
                                id: Uuid::new_v4().to_string(),
                                user_id: user_id.to_string(),
                                symbol: symbol.to_string(),
                                side: PositionSide::Short,
                                quantity: final_closed_qty,
                                entry_price: pos.entry_price,
                                exit_price: avg_exit_price,
                                realized_pnl: final_realized_pnl,
                                created_at: pos.created_at,
                                closed_at: now,
                            };
                            self.insert_position_history_in_tx(tx, &history).await?;
                            self.delete_position_in_tx(tx, user_id, symbol).await?;
                        } else {
                            // Flipped to Long: record history for closed Short position, open new Long position
                            let final_closed_qty = pos.closed_quantity + close_qty;
                            let final_exit_value = pos.total_exit_value + (close_qty * price);
                            let final_realized_pnl = pos.realized_pnl + trade_pnl;
                            let avg_exit_price = if final_closed_qty > 0 {
                                final_exit_value / final_closed_qty
                            } else {
                                price
                            };

                            let history = PositionHistory {
                                id: Uuid::new_v4().to_string(),
                                user_id: user_id.to_string(),
                                symbol: symbol.to_string(),
                                side: PositionSide::Short,
                                quantity: final_closed_qty,
                                entry_price: pos.entry_price,
                                exit_price: avg_exit_price,
                                realized_pnl: final_realized_pnl,
                                created_at: pos.created_at,
                                closed_at: now,
                            };
                            self.insert_position_history_in_tx(tx, &history).await?;

                            let remaining_long_qty = qty - pos.quantity;
                            pos.id = Uuid::new_v4().to_string();
                            pos.side = PositionSide::Long;
                            pos.quantity = remaining_long_qty;
                            pos.entry_price = price;
                            pos.realized_pnl = 0;
                            pos.closed_quantity = 0;
                            pos.total_exit_value = 0;
                            pos.created_at = now;
                            pos.updated_at = now;
                            self.upsert_position_in_tx(tx, &pos).await?;
                        }
                    }
                }
            }
        }

        Ok(())
    }

    fn row_to_order(&self, row: &sqlx::sqlite::SqliteRow) -> Result<Order, AppError> {
        let side_str: String = row.get("side");
        let order_type_str: String = row.get("order_type");
        let status_str: String = row.get("status");

        let side = OrderSide::from_str(&side_str)
            .map_err(|e| AppError::Internal(format!("Invalid side in db: {}", e)))?;
        let order_type = OrderType::from_str(&order_type_str)
            .map_err(|e| AppError::Internal(format!("Invalid order_type in db: {}", e)))?;
        let status = OrderStatus::from_str(&status_str)
            .map_err(|e| AppError::Internal(format!("Invalid status in db: {}", e)))?;

        Ok(Order {
            id: row.get("id"),
            user_id: row.get("user_id"),
            symbol: row.get("symbol"),
            side,
            order_type,
            price: row.get("price"),
            quantity: row.get("quantity"),
            filled_quantity: row.get("filled_quantity"),
            remaining_quantity: row.get("remaining_quantity"),
            status,
            created_at: row.get("created_at"),
            updated_at: row.get("updated_at"),
        })
    }

    fn row_to_trade(&self, row: &sqlx::sqlite::SqliteRow) -> Result<Trade, AppError> {
        let taker_side_str: String = row.get("taker_side");
        let taker_side = OrderSide::from_str(&taker_side_str)
            .map_err(|e| AppError::Internal(format!("Invalid taker_side in db: {}", e)))?;

        Ok(Trade {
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
        })
    }

    fn row_to_position(&self, row: &sqlx::sqlite::SqliteRow) -> Result<Position, AppError> {
        let side_str: String = row.get("side");
        let side = PositionSide::from_str(&side_str)
            .map_err(|e| AppError::Internal(format!("Invalid position side in db: {}", e)))?;

        Ok(Position {
            id: row.get("id"),
            user_id: row.get("user_id"),
            symbol: row.get("symbol"),
            side,
            quantity: row.get("quantity"),
            entry_price: row.get("entry_price"),
            realized_pnl: row.get("realized_pnl"),
            closed_quantity: row.get("closed_quantity"),
            total_exit_value: row.get("total_exit_value"),
            created_at: row.get("created_at"),
            updated_at: row.get("updated_at"),
        })
    }

    fn row_to_position_history(
        &self,
        row: &sqlx::sqlite::SqliteRow,
    ) -> Result<PositionHistory, AppError> {
        let side_str: String = row.get("side");
        let side = PositionSide::from_str(&side_str)
            .map_err(|e| AppError::Internal(format!("Invalid position side in db: {}", e)))?;

        Ok(PositionHistory {
            id: row.get("id"),
            user_id: row.get("user_id"),
            symbol: row.get("symbol"),
            side,
            quantity: row.get("quantity"),
            entry_price: row.get("entry_price"),
            exit_price: row.get("exit_price"),
            realized_pnl: row.get("realized_pnl"),
            created_at: row.get("created_at"),
            closed_at: row.get("closed_at"),
        })
    }
}

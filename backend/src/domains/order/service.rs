use super::dto::{
    CancelAllOrdersResponse, CancelOrderResponse, ClosePositionResponse, OrderResponse,
    PlaceOrderRequest, PlaceOrderResponse, PositionHistoryResponse, PositionResponse,
    TradeResponse, WsUserSnapshotPayload,
};
use super::model::{Order, OrderStatus, Trade};
use super::repo::OrderRepository;
use crate::error::AppError;
use chrono::Utc;
use std::sync::Arc;
use uuid::Uuid;

#[derive(Clone)]
pub struct OrderService {
    repo: Arc<OrderRepository>,
}

impl OrderService {
    pub fn new(repo: Arc<OrderRepository>) -> Self {
        Self { repo }
    }

    pub async fn place_order(
        &self,
        user_id: &str,
        req: PlaceOrderRequest,
    ) -> Result<PlaceOrderResponse, AppError> {
        req.validate()?;
        self.execute_order(user_id, req).await
    }

    /// Match and store an order that is already validated. `close_position` calls this directly:
    /// a position may exceed MAX_ORDER_QUANTITY (several allowed orders add up), and must stay closable.
    async fn execute_order(
        &self,
        user_id: &str,
        req: PlaceOrderRequest,
    ) -> Result<PlaceOrderResponse, AppError> {
        let now = Utc::now().timestamp_millis();
        let taker_id = Uuid::new_v4().to_string();
        let symbol = req.symbol.trim().to_uppercase();

        let mut tx = self.repo.begin_immediate_tx().await?;

        // 1. Find eligible resting counter-orders
        let resting_orders = match req.order_type {
            super::model::OrderType::Limit => {
                self.repo
                    .find_eligible_resting_orders(&mut tx, &symbol, req.side, req.price)
                    .await?
            }
            super::model::OrderType::Market => {
                self.repo
                    .find_eligible_resting_orders_market(&mut tx, &symbol, req.side)
                    .await?
            }
        };

        let mut remaining_taker_qty = req.quantity;
        let mut filled_taker_qty = 0;
        let mut generated_trades = Vec::new();

        // 2. Execute matching algorithm (Price-Time Priority with Partial Fills)
        for mut resting in resting_orders {
            if remaining_taker_qty == 0 {
                break;
            }

            let fill_qty = remaining_taker_qty.min(resting.remaining_quantity);
            if fill_qty == 0 {
                continue;
            }

            // Update resting order
            resting.filled_quantity += fill_qty;
            resting.remaining_quantity -= fill_qty;
            resting.status = if resting.remaining_quantity == 0 {
                OrderStatus::Filled
            } else {
                OrderStatus::PartiallyFilled
            };
            resting.updated_at = now;

            self.repo.update_order(&mut tx, &resting).await?;

            // Determine trade execution price
            let trade_price = if resting.order_type == super::model::OrderType::Market {
                if req.order_type == super::model::OrderType::Limit {
                    req.price
                } else if resting.price > 0 {
                    resting.price
                } else {
                    req.price
                }
            } else {
                resting.price
            };

            // Create Trade record
            let (buy_id, sell_id, buyer_uid, seller_uid) = match req.side {
                super::model::OrderSide::Buy => (
                    taker_id.clone(),
                    resting.id.clone(),
                    user_id.to_string(),
                    resting.user_id.clone(),
                ),
                super::model::OrderSide::Sell => (
                    resting.id.clone(),
                    taker_id.clone(),
                    resting.user_id.clone(),
                    user_id.to_string(),
                ),
            };

            let trade = Trade {
                id: Uuid::new_v4().to_string(),
                symbol: symbol.clone(),
                buy_order_id: buy_id,
                sell_order_id: sell_id,
                buyer_user_id: buyer_uid,
                seller_user_id: seller_uid,
                price: trade_price,
                quantity: fill_qty,
                taker_side: req.side,
                created_at: now,
            };

            generated_trades.push(trade);

            remaining_taker_qty -= fill_qty;
            filled_taker_qty += fill_qty;
        }

        // 3. Finalize taker order state (remains OPEN / PARTIALLY_FILLED until filled)
        let taker_status = if remaining_taker_qty == 0 {
            OrderStatus::Filled
        } else if filled_taker_qty > 0 {
            OrderStatus::PartiallyFilled
        } else {
            OrderStatus::Open
        };

        // Determine price to record for order
        let order_price = match req.order_type {
            super::model::OrderType::Limit => req.price,
            super::model::OrderType::Market => {
                if !generated_trades.is_empty() {
                    let total_val: i64 =
                        generated_trades.iter().map(|t| t.price * t.quantity).sum();
                    total_val / filled_taker_qty
                } else {
                    req.price
                }
            }
        };

        let taker_order = Order {
            id: taker_id,
            user_id: user_id.to_string(),
            symbol: symbol.clone(),
            side: req.side,
            order_type: req.order_type,
            price: order_price,
            quantity: req.quantity,
            filled_quantity: filled_taker_qty,
            remaining_quantity: remaining_taker_qty,
            status: taker_status,
            created_at: now,
            updated_at: now,
        };

        self.repo.insert_order(&mut tx, &taker_order).await?;

        // 4. Save Trades and update Positions for both Buyer and Seller
        if !generated_trades.is_empty() {
            self.repo.insert_trades(&mut tx, &generated_trades).await?;
            for trade in &generated_trades {
                self.repo
                    .apply_trade_to_positions_in_tx(&mut tx, trade)
                    .await?;
            }
        }

        tx.commit().await?;

        Ok(PlaceOrderResponse {
            order: OrderResponse::from(taker_order),
            trades: generated_trades
                .into_iter()
                .map(TradeResponse::from)
                .collect(),
        })
    }

    pub async fn list_user_orders(
        &self,
        user_id: &str,
        status: Option<OrderStatus>,
        symbol: Option<&str>,
        limit: Option<i64>,
    ) -> Result<Vec<OrderResponse>, AppError> {
        let max_limit = limit.unwrap_or(50).clamp(1, 200);
        let orders = self
            .repo
            .get_orders_by_user(user_id, status, symbol, max_limit)
            .await?;
        Ok(orders.into_iter().map(OrderResponse::from).collect())
    }

    pub async fn list_user_trades(
        &self,
        user_id: &str,
        symbol: Option<&str>,
        limit: Option<i64>,
    ) -> Result<Vec<TradeResponse>, AppError> {
        let max_limit = limit.unwrap_or(50).clamp(1, 200);
        let trades = self
            .repo
            .get_trades_by_user(user_id, symbol, max_limit)
            .await?;
        Ok(trades.into_iter().map(TradeResponse::from).collect())
    }

    pub async fn get_order(&self, user_id: &str, id: &str) -> Result<OrderResponse, AppError> {
        let order = self
            .repo
            .get_order_by_id(id)
            .await?
            .ok_or_else(|| AppError::NotFound(format!("Order with id '{}' not found", id)))?;

        if order.user_id != user_id {
            return Err(AppError::Forbidden(
                "You do not have permission to view this order".to_string(),
            ));
        }

        Ok(OrderResponse::from(order))
    }

    pub async fn cancel_order(
        &self,
        user_id: &str,
        id: &str,
    ) -> Result<CancelOrderResponse, AppError> {
        let existing = self
            .repo
            .get_order_by_id(id)
            .await?
            .ok_or_else(|| AppError::NotFound(format!("Order with id '{}' not found", id)))?;

        if existing.user_id != user_id {
            return Err(AppError::Forbidden(
                "You do not have permission to cancel this order".to_string(),
            ));
        }

        let now = Utc::now().timestamp_millis();
        let mut tx = self.repo.begin_immediate_tx().await?;

        let cancelled_order = self
            .repo
            .cancel_order_in_tx(&mut tx, id, now)
            .await?
            .ok_or_else(|| AppError::NotFound(format!("Order with id '{}' not found", id)))?;

        tx.commit().await?;

        Ok(CancelOrderResponse {
            order: OrderResponse::from(cancelled_order),
            message: "Order successfully cancelled".to_string(),
        })
    }

    pub async fn cancel_all_orders(
        &self,
        user_id: &str,
        symbol: Option<&str>,
    ) -> Result<CancelAllOrdersResponse, AppError> {
        let now = Utc::now().timestamp_millis();
        let mut tx = self.repo.begin_immediate_tx().await?;

        let cancelled = self
            .repo
            .cancel_all_orders_in_tx(&mut tx, user_id, symbol, now)
            .await?;

        tx.commit().await?;

        let count = cancelled.len();
        let msg = if let Some(sym) = symbol {
            format!("Successfully cancelled {} open order(s) for {}", count, sym)
        } else {
            format!("Successfully cancelled {} open order(s)", count)
        };

        Ok(CancelAllOrdersResponse {
            cancelled_count: count,
            orders: cancelled.into_iter().map(OrderResponse::from).collect(),
            message: msg,
        })
    }

    pub async fn close_position(
        &self,
        user_id: &str,
        symbol: &str,
    ) -> Result<ClosePositionResponse, AppError> {
        let symbol_clean = symbol.trim().to_uppercase();
        if symbol_clean.is_empty() {
            return Err(AppError::BadRequest("Symbol cannot be empty".to_string()));
        }

        let positions = self.repo.get_user_positions(user_id).await?;
        let active_pos = positions.into_iter().find(|p| p.symbol == symbol_clean);

        let Some(pos) = active_pos else {
            return Err(AppError::BadRequest(format!(
                "No active open position to close for symbol {}",
                symbol_clean
            )));
        };

        if pos.quantity <= 0 {
            return Err(AppError::BadRequest(format!(
                "No active open position to close for symbol {}",
                symbol_clean
            )));
        }

        // Determine closing order side: Long position -> SELL to close; Short position -> BUY to close
        let side = match pos.side {
            super::model::PositionSide::Long => super::model::OrderSide::Sell,
            super::model::PositionSide::Short => super::model::OrderSide::Buy,
        };

        let close_qty = pos.quantity;

        // Place Market order to close position
        let req = PlaceOrderRequest {
            symbol: symbol_clean.clone(),
            side,
            order_type: super::model::OrderType::Market,
            price: 0,
            quantity: close_qty,
        };

        req.validate_basic()?;
        let order_res = self.execute_order(user_id, req).await?;

        let msg = format!(
            "Position of {} {} closed with {} order",
            close_qty, symbol_clean, side
        );

        Ok(ClosePositionResponse {
            symbol: symbol_clean,
            closed_quantity: close_qty,
            order: order_res.order,
            trades: order_res.trades,
            message: msg,
        })
    }

    pub async fn get_user_positions(
        &self,
        user_id: &str,
    ) -> Result<Vec<PositionResponse>, AppError> {
        let positions = self.repo.get_user_positions(user_id).await?;

        let mut responses = Vec::with_capacity(positions.len());
        for pos in positions {
            // Get latest trade price for symbol to calculate live mark price and unrealized PnL
            let recent_trades = self
                .repo
                .get_trades_by_user(user_id, Some(&pos.symbol), 1)
                .await?;
            let mark_price = recent_trades
                .first()
                .map(|t| t.price)
                .unwrap_or(pos.entry_price);

            let (unrealized_pnl, unrealized_pnl_pct) = match pos.side {
                super::model::PositionSide::Long => {
                    let pnl = pos.quantity * (mark_price - pos.entry_price);
                    let pct = if pos.entry_price > 0 {
                        ((mark_price - pos.entry_price) as f64 / pos.entry_price as f64) * 100.0
                    } else {
                        0.0
                    };
                    (pnl, pct)
                }
                super::model::PositionSide::Short => {
                    let pnl = pos.quantity * (pos.entry_price - mark_price);
                    let pct = if pos.entry_price > 0 {
                        ((pos.entry_price - mark_price) as f64 / pos.entry_price as f64) * 100.0
                    } else {
                        0.0
                    };
                    (pnl, pct)
                }
            };

            responses.push(PositionResponse {
                id: pos.id,
                symbol: pos.symbol,
                side: pos.side,
                quantity: pos.quantity,
                entry_price: pos.entry_price,
                mark_price,
                unrealized_pnl,
                unrealized_pnl_pct,
                created_at: pos.created_at,
                updated_at: pos.updated_at,
            });
        }

        Ok(responses)
    }

    pub async fn get_user_position_history(
        &self,
        user_id: &str,
        symbol: Option<&str>,
        limit: Option<i64>,
    ) -> Result<Vec<PositionHistoryResponse>, AppError> {
        let max_limit = limit.unwrap_or(50).clamp(1, 200);
        let history = self
            .repo
            .get_user_position_history(user_id, symbol, max_limit)
            .await?;

        Ok(history
            .into_iter()
            .map(|h| PositionHistoryResponse {
                id: h.id,
                symbol: h.symbol,
                side: h.side,
                quantity: h.quantity,
                entry_price: h.entry_price,
                exit_price: h.exit_price,
                realized_pnl: h.realized_pnl,
                created_at: h.created_at,
                closed_at: h.closed_at,
            })
            .collect())
    }

    pub async fn get_user_snapshot(
        &self,
        user_id: &str,
    ) -> Result<WsUserSnapshotPayload, AppError> {
        let positions = self.get_user_positions(user_id).await?;
        let position_history = self
            .get_user_position_history(user_id, None, Some(50))
            .await?;
        let open_orders = self
            .repo
            .get_open_orders_by_user(user_id, None, 50)
            .await?
            .into_iter()
            .map(OrderResponse::from)
            .collect();
        let trades = self.list_user_trades(user_id, None, Some(50)).await?;
        let timestamp = Utc::now().timestamp_millis();

        Ok(WsUserSnapshotPayload {
            r#type: "user_snapshot".to_string(),
            timestamp,
            positions,
            position_history,
            open_orders,
            trades,
        })
    }
}

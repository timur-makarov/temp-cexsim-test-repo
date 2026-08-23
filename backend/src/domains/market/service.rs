use super::dto::{
    CandlePoint, HealthResponse, OrderBookDepthResponse, TradeHistoryResponse, WsDepthPayload,
    WsSnapshotPayload,
};
use super::repo::MarketRepository;
use crate::domains::order::dto::TradeResponse;
use crate::error::AppError;
use chrono::Utc;
use std::sync::Arc;

#[derive(Clone)]
pub struct MarketService {
    repo: Arc<MarketRepository>,
}

impl MarketService {
    pub fn new(repo: Arc<MarketRepository>) -> Self {
        Self { repo }
    }

    pub async fn get_orderbook_depth(
        &self,
        symbol: &str,
    ) -> Result<OrderBookDepthResponse, AppError> {
        let symbol_clean = symbol.trim().to_uppercase();
        let bids = self.repo.get_bids_depth(&symbol_clean).await?;
        let asks = self.repo.get_asks_depth(&symbol_clean).await?;
        let timestamp = Utc::now().timestamp_millis();

        Ok(OrderBookDepthResponse {
            symbol: symbol_clean,
            bids,
            asks,
            timestamp,
        })
    }

    pub async fn get_bounded_depth_and_trades(
        &self,
        symbol: &str,
        depth_pct: f64,
        trade_limit: i64,
    ) -> Result<WsSnapshotPayload, AppError> {
        let symbol_clean = symbol.trim().to_uppercase();
        let bids = self.repo.get_bids_depth(&symbol_clean).await?;
        let asks = self.repo.get_asks_depth(&symbol_clean).await?;
        let trades = self
            .repo
            .get_recent_trades(&symbol_clean, trade_limit)
            .await?;
        let timestamp = Utc::now().timestamp_millis();

        let best_bid = bids.first().map(|b| b.price);
        let best_ask = asks.first().map(|a| a.price);

        let mid_price = match (best_bid, best_ask) {
            (Some(b), Some(a)) => (b + a) / 2,
            (Some(b), None) => b,
            (None, Some(a)) => a,
            (None, None) => trades.first().map(|t| t.price).unwrap_or(0),
        };

        let (filtered_bids, filtered_asks) = if mid_price > 0 {
            let min_bid = (mid_price as f64 * (1.0 - depth_pct)).floor() as i64;
            let max_ask = (mid_price as f64 * (1.0 + depth_pct)).ceil() as i64;

            let fb: Vec<_> = bids.into_iter().filter(|b| b.price >= min_bid).collect();
            let fa: Vec<_> = asks.into_iter().filter(|a| a.price <= max_ask).collect();
            (fb, fa)
        } else {
            (bids, asks)
        };

        Ok(WsSnapshotPayload {
            r#type: "snapshot".to_string(),
            symbol: symbol_clean,
            timestamp,
            depth: WsDepthPayload {
                mid_price,
                bids: filtered_bids,
                asks: filtered_asks,
            },
            trades: trades.into_iter().map(TradeResponse::from).collect(),
        })
    }

    pub async fn get_recent_trades(
        &self,
        symbol: &str,
        limit: Option<i64>,
    ) -> Result<TradeHistoryResponse, AppError> {
        let symbol_clean = symbol.trim().to_uppercase();
        let limit = limit.unwrap_or(50).clamp(1, 100);

        let trades = self.repo.get_recent_trades(&symbol_clean, limit).await?;

        Ok(TradeHistoryResponse {
            symbol: symbol_clean,
            trades: trades.into_iter().map(TradeResponse::from).collect(),
        })
    }

    pub async fn get_chart_data(
        &self,
        symbol: &str,
        start_ts: i64,
        end_ts: i64,
        interval_str: Option<&str>,
    ) -> Result<Vec<CandlePoint>, AppError> {
        let symbol_clean = symbol.trim().to_uppercase();
        if start_ts > end_ts {
            return Err(AppError::BadRequest(
                "start_ts must be less than or equal to end_ts".to_string(),
            ));
        }

        let (resolution, interval_secs) = interval_to_resolution_and_secs(interval_str)?;
        let start_bucket = (start_ts / interval_secs) * interval_secs;

        if !resolution.is_empty() {
            return self
                .repo
                .get_candles(&symbol_clean, resolution, start_bucket, end_ts)
                .await;
        }

        // Custom resolution fallback: aggregate from 1s pre-aggregated candles
        let one_sec_candles = self
            .repo
            .get_candles(&symbol_clean, "1s", start_bucket, end_ts)
            .await?;

        if one_sec_candles.is_empty() {
            return Ok(Vec::new());
        }

        let mut candles: Vec<CandlePoint> = Vec::new();
        let mut current_bucket_time: Option<i64> = None;
        let mut open = 0.0;
        let mut high = 0.0;
        let mut low = 0.0;
        let mut close = 0.0;
        let mut volume = 0i64;

        for c in one_sec_candles {
            let bucket_ts = (c.time / interval_secs) * interval_secs;
            match current_bucket_time {
                Some(curr) if curr == bucket_ts => {
                    if c.high > high {
                        high = c.high;
                    }
                    if c.low < low {
                        low = c.low;
                    }
                    close = c.close;
                    volume += c.volume;
                }
                Some(curr) => {
                    candles.push(CandlePoint {
                        time: curr,
                        open,
                        high,
                        low,
                        close,
                        volume,
                    });

                    current_bucket_time = Some(bucket_ts);
                    open = c.open;
                    high = c.high;
                    low = c.low;
                    close = c.close;
                    volume = c.volume;
                }
                None => {
                    current_bucket_time = Some(bucket_ts);
                    open = c.open;
                    high = c.high;
                    low = c.low;
                    close = c.close;
                    volume = c.volume;
                }
            }
        }

        if let Some(curr) = current_bucket_time {
            candles.push(CandlePoint {
                time: curr,
                open,
                high,
                low,
                close,
                volume,
            });
        }

        Ok(candles)
    }

    pub async fn get_health(&self) -> Result<HealthResponse, AppError> {
        self.repo.check_health().await?;
        Ok(HealthResponse {
            status: "OK".to_string(),
            database: "CONNECTED".to_string(),
            version: env!("CARGO_PKG_VERSION").to_string(),
        })
    }
}

fn parse_interval(s: &str) -> Result<i64, AppError> {
    let s = s.trim().to_lowercase();
    if let Ok(num) = s.parse::<i64>() {
        if num <= 0 {
            return Err(AppError::BadRequest(
                "Interval must be positive".to_string(),
            ));
        }
        return Ok(num);
    }

    if s.ends_with('s') {
        let num: i64 = s[..s.len() - 1]
            .parse()
            .map_err(|_| AppError::BadRequest(format!("Invalid interval format: {}", s)))?;
        if num <= 0 {
            return Err(AppError::BadRequest(
                "Interval must be positive".to_string(),
            ));
        }
        Ok(num)
    } else if s.ends_with('m') {
        let num: i64 = s[..s.len() - 1]
            .parse()
            .map_err(|_| AppError::BadRequest(format!("Invalid interval format: {}", s)))?;
        if num <= 0 {
            return Err(AppError::BadRequest(
                "Interval must be positive".to_string(),
            ));
        }
        Ok(num * 60)
    } else if s.ends_with('h') {
        let num: i64 = s[..s.len() - 1]
            .parse()
            .map_err(|_| AppError::BadRequest(format!("Invalid interval format: {}", s)))?;
        if num <= 0 {
            return Err(AppError::BadRequest(
                "Interval must be positive".to_string(),
            ));
        }
        Ok(num * 3600)
    } else if s.ends_with('d') {
        let num: i64 = s[..s.len() - 1]
            .parse()
            .map_err(|_| AppError::BadRequest(format!("Invalid interval format: {}", s)))?;
        if num <= 0 {
            return Err(AppError::BadRequest(
                "Interval must be positive".to_string(),
            ));
        }
        Ok(num * 86400)
    } else {
        Err(AppError::BadRequest(format!(
            "Invalid interval '{}'. Supported formats: 1s, 5s, 1m, 5m, 15m, 1h, 1d, etc.",
            s
        )))
    }
}

fn interval_to_resolution_and_secs(
    interval_str: Option<&str>,
) -> Result<(&'static str, i64), AppError> {
    let secs = match interval_str {
        Some(s) => parse_interval(s)?,
        None => 60,
    };
    let resolution = match secs {
        1 => "1s",
        5 => "5s",
        60 => "1m",
        300 => "5m",
        900 => "15m",
        3600 => "1h",
        86400 => "1d",
        _ => "",
    };
    Ok((resolution, secs))
}

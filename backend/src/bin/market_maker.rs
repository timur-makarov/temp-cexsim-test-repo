use rand::Rng;
use reqwest::Client;
use serde::{Deserialize, Serialize};
use std::env;
use std::sync::atomic::{AtomicBool, AtomicI64, AtomicU64, Ordering};
use std::sync::Arc;
use std::time::Duration;
use tokio::time::sleep;

#[derive(Debug, Serialize, Deserialize)]
struct CreateUserReq {
    username: String,
}

#[derive(Debug, Serialize, Deserialize)]
struct UserResp {
    id: String,
    username: String,
    api_key: String,
}

#[derive(Debug, Serialize, Deserialize)]
struct PlaceOrderReq {
    symbol: String,
    side: String,
    order_type: String,
    price: i64,
    quantity: i64,
}

#[derive(Debug, Serialize, Deserialize)]
struct TradeResp {
    id: String,
    price: i64,
    quantity: i64,
}

#[derive(Debug, Serialize, Deserialize)]
struct PlaceOrderResp {
    order: serde_json::Value,
    trades: Vec<TradeResp>,
}

#[derive(Debug, Serialize, Deserialize)]
struct PriceLevel {
    price: i64,
    quantity: i64,
    order_count: i64,
}

#[derive(Debug, Serialize, Deserialize)]
struct DepthResp {
    symbol: String,
    bids: Vec<PriceLevel>,
    asks: Vec<PriceLevel>,
}

#[derive(Debug, Serialize, Deserialize)]
struct CandleResp {
    time: i64,
    open: f64,
    high: f64,
    low: f64,
    close: f64,
    volume: i64,
}

#[derive(Clone)]
#[allow(dead_code)]
struct BotAccount {
    name: String,
    api_key: String,
}

struct MarketMakerConfig {
    url: String,
    symbol: String,
    bots_count: usize,
    initial_price_cents: i64,
    volatility: f64,
    interval_ms: u64,
    duration_secs: Option<u64>,
}

impl MarketMakerConfig {
    fn from_args() -> Self {
        let mut url = env::var("MARKET_URL")
            .or_else(|_| env::var("URL"))
            .unwrap_or_else(|_| "http://127.0.0.1:8080".to_string());
        let mut symbol = env::var("SYMBOL")
            .unwrap_or_else(|_| "BTC-USD".to_string())
            .to_uppercase();
        let mut bots_count = env::var("BOTS_COUNT")
            .or_else(|_| env::var("BOTS"))
            .ok()
            .and_then(|v| v.parse().ok())
            .unwrap_or(6usize);
        let mut initial_price = env::var("INITIAL_PRICE")
            .ok()
            .and_then(|v| v.parse().ok())
            .unwrap_or(100.0f64);
        let mut volatility = env::var("VOLATILITY")
            .ok()
            .and_then(|v| v.parse().ok())
            .unwrap_or(0.005f64);
        let mut interval_ms = env::var("INTERVAL_MS")
            .ok()
            .and_then(|v| v.parse().ok())
            .unwrap_or(100u64);
        let mut duration_secs: Option<u64> = env::var("DURATION_SECS")
            .or_else(|_| env::var("DURATION"))
            .ok()
            .and_then(|v| v.parse().ok());

        let args: Vec<String> = env::args().collect();
        let mut i = 1;
        while i < args.len() {
            match args[i].as_str() {
                "--url" => {
                    if i + 1 < args.len() {
                        url = args[i + 1].clone();
                        i += 1;
                    }
                }
                "--symbol" => {
                    if i + 1 < args.len() {
                        symbol = args[i + 1].to_uppercase();
                        i += 1;
                    }
                }
                "--bots" => {
                    if i + 1 < args.len() {
                        if let Ok(b) = args[i + 1].parse() {
                            bots_count = usize::max(3, b);
                        }
                        i += 1;
                    }
                }
                "--initial-price" => {
                    if i + 1 < args.len() {
                        if let Ok(p) = args[i + 1].parse() {
                            initial_price = p;
                        }
                        i += 1;
                    }
                }
                "--volatility" => {
                    if i + 1 < args.len() {
                        if let Ok(v) = args[i + 1].parse() {
                            volatility = v;
                        }
                        i += 1;
                    }
                }
                "--interval-ms" => {
                    if i + 1 < args.len() {
                        if let Ok(d) = args[i + 1].parse() {
                            interval_ms = d;
                        }
                        i += 1;
                    }
                }
                "--duration" => {
                    if i + 1 < args.len() {
                        if let Ok(d) = args[i + 1].parse() {
                            duration_secs = Some(d);
                        }
                        i += 1;
                    }
                }
                _ => {}
            }
            i += 1;
        }

        Self {
            url,
            symbol,
            bots_count,
            initial_price_cents: (initial_price * 100.0).round() as i64,
            volatility,
            interval_ms,
            duration_secs,
        }
    }
}

#[tokio::main]
async fn main() -> Result<(), Box<dyn std::error::Error>> {
    let config = MarketMakerConfig::from_args();
    let client = Client::builder().timeout(Duration::from_secs(5)).build()?;

    println!("=======================================================");
    println!("  🚀 Market Maker Activity Generator Launching");
    println!("  Target URL      : {}", config.url);
    println!("  Symbol          : {}", config.symbol);
    println!("  Bots Count      : {}", config.bots_count);
    println!(
        "  Initial Price   : ${:.2}",
        config.initial_price_cents as f64 / 100.0
    );
    println!("  Volatility      : {}", config.volatility);
    println!("  Interval        : {}ms", config.interval_ms);
    if let Some(d) = config.duration_secs {
        println!("  Duration        : {}s", d);
    } else {
        println!("  Duration        : Infinite (Press Ctrl+C to stop)");
    }
    println!("=======================================================\n");

    // 1. Check Server Health
    let health_url = format!("{}/api/v1/health", config.url);
    match client.get(&health_url).send().await {
        Ok(resp) if resp.status().is_success() => {
            println!("✅ Server is healthy and reachable.");
        }
        Ok(resp) => {
            eprintln!("❌ Server returned non-200 status: {}", resp.status());
            std::process::exit(1);
        }
        Err(e) => {
            eprintln!("❌ Cannot connect to server at {}: {}", config.url, e);
            std::process::exit(1);
        }
    }

    // 2. Initialize Stateless Bot Accounts
    let run_id = chrono::Utc::now().timestamp_millis() % 10000;
    let mut bots = Vec::new();
    for i in 0..config.bots_count {
        let is_maker = i < 2;
        let role = if is_maker { "maker" } else { "taker" };
        let bot_name = format!("bot_{}_{}_{}", role, i + 1, run_id);
        bots.push(BotAccount {
            name: bot_name.clone(),
            api_key: format!("bot:{}", bot_name),
        });
    }

    println!(
        "🤖 Successfully initialized {} stateless bot accounts.",
        bots.len()
    );

    let fair_price = Arc::new(AtomicI64::new(config.initial_price_cents));
    let running = Arc::new(AtomicBool::new(true));
    let orders_placed = Arc::new(AtomicU64::new(0));
    let trades_executed = Arc::new(AtomicU64::new(0));

    // Handle Ctrl+C
    let running_clone = running.clone();
    tokio::spawn(async move {
        tokio::signal::ctrl_c().await.ok();
        println!("\n🛑 Graceful shutdown signal received...");
        running_clone.store(false, Ordering::SeqCst);
    });

    if let Some(d) = config.duration_secs {
        let running_clone = running.clone();
        tokio::spawn(async move {
            sleep(Duration::from_secs(d)).await;
            println!("\n⏱️ Configured duration reached.");
            running_clone.store(false, Ordering::SeqCst);
        });
    }

    // 3. Spawn Fair Price Engine (Mean-reverting random walk)
    {
        let fair_price = fair_price.clone();
        let running = running.clone();
        let init_price = config.initial_price_cents as f64;
        let vol = config.volatility;

        tokio::spawn(async move {
            while running.load(Ordering::Relaxed) {
                sleep(Duration::from_millis(200)).await;
                let curr = fair_price.load(Ordering::Relaxed) as f64;

                let next_price = {
                    let mut rng = rand::thread_rng();
                    let mean_reversion = 0.05 * (init_price - curr);
                    let shock = (rng.gen_range(-1.0..1.0)) * vol * curr;
                    let new_price = curr + mean_reversion + shock;
                    let min_price = init_price * 0.6;
                    let max_price = init_price * 1.4;
                    new_price.clamp(min_price, max_price).round() as i64
                };

                fair_price.store(next_price, Ordering::Relaxed);
            }
        });
    }

    // 4. Spawn Maker Bot Tasks
    let maker_bots: Vec<BotAccount> = bots.iter().take(2).cloned().collect();
    for (idx, maker) in maker_bots.into_iter().enumerate() {
        let client = client.clone();
        let url = config.url.clone();
        let symbol = config.symbol.clone();
        let fair_price = fair_price.clone();
        let running = running.clone();
        let orders_placed = orders_placed.clone();
        let interval_ms = config.interval_ms;

        tokio::spawn(async move {
            let mut active_orders: Vec<String> = Vec::new();

            while running.load(Ordering::Relaxed) {
                sleep(Duration::from_millis(interval_ms * 2 + (idx as u64 * 50))).await;
                let mid = fair_price.load(Ordering::Relaxed);

                // Cancel 1-2 older resting orders when queue grows to keep liquidity tightly centered around mid
                if active_orders.len() > 16 {
                    let old_id = active_orders.remove(0);
                    let _ = client
                        .delete(format!("{}/api/v1/orders/{}", url, old_id))
                        .header("Authorization", format!("Bearer {}", maker.api_key))
                        .send()
                        .await;
                }

                // 0.01% Tick Size (1 basis point / 0.0001 of mid price)
                let tick_size = (((mid as f64) * 0.0001).round() as i64).max(1);

                // Generate discrete CEX-style liquidity ladders at exact 0.01% tick steps
                let (bids, asks) = {
                    let mut rng = rand::thread_rng();
                    let mut bids = Vec::new();
                    // Place 4 discrete depth levels below mid
                    for level in 1..=4 {
                        let price = mid - (level * tick_size);
                        if price > 0 {
                            let quantity = rng.gen_range(10..=40);
                            bids.push((price, quantity));
                        }
                    }
                    let mut asks = Vec::new();
                    // Place 4 discrete depth levels above mid
                    for level in 1..=4 {
                        let price = mid + (level * tick_size);
                        let quantity = rng.gen_range(10..=40);
                        asks.push((price, quantity));
                    }
                    (bids, asks)
                };

                // Place Bids on exact tick grid
                for (price, quantity) in bids {
                    let req = PlaceOrderReq {
                        symbol: symbol.clone(),
                        side: "BUY".to_string(),
                        order_type: "LIMIT".to_string(),
                        price,
                        quantity,
                    };

                    if let Ok(resp) = client
                        .post(format!("{}/api/v1/orders", url))
                        .header("Authorization", format!("Bearer {}", maker.api_key))
                        .json(&req)
                        .send()
                        .await
                    {
                        if resp.status().is_success() {
                            orders_placed.fetch_add(1, Ordering::Relaxed);
                            if let Ok(body) = resp.json::<PlaceOrderResp>().await {
                                if let Some(id) = body.order.get("id").and_then(|v| v.as_str()) {
                                    active_orders.push(id.to_string());
                                }
                            }
                        }
                    }
                }

                // Place Asks on exact tick grid
                for (price, quantity) in asks {
                    let req = PlaceOrderReq {
                        symbol: symbol.clone(),
                        side: "SELL".to_string(),
                        order_type: "LIMIT".to_string(),
                        price,
                        quantity,
                    };

                    if let Ok(resp) = client
                        .post(format!("{}/api/v1/orders", url))
                        .header("Authorization", format!("Bearer {}", maker.api_key))
                        .json(&req)
                        .send()
                        .await
                    {
                        if resp.status().is_success() {
                            orders_placed.fetch_add(1, Ordering::Relaxed);
                            if let Ok(body) = resp.json::<PlaceOrderResp>().await {
                                if let Some(id) = body.order.get("id").and_then(|v| v.as_str()) {
                                    active_orders.push(id.to_string());
                                }
                            }
                        }
                    }
                }
            }
        });
    }

    // 5. Spawn Taker Bot Tasks
    let taker_bots: Vec<BotAccount> = bots.into_iter().skip(2).collect();
    for (idx, taker) in taker_bots.into_iter().enumerate() {
        let client = client.clone();
        let url = config.url.clone();
        let symbol = config.symbol.clone();
        let fair_price = fair_price.clone();
        let running = running.clone();
        let orders_placed = orders_placed.clone();
        let trades_executed = trades_executed.clone();
        let interval_ms = config.interval_ms;

        tokio::spawn(async move {
            while running.load(Ordering::Relaxed) {
                let jitter = {
                    let mut rng = rand::thread_rng();
                    rng.gen_range(0..interval_ms)
                };
                sleep(Duration::from_millis(
                    interval_ms + jitter + (idx as u64 * 30),
                ))
                .await;

                let mid = fair_price.load(Ordering::Relaxed);
                let tick_size = (((mid as f64) * 0.0001).round() as i64).max(1);

                // Takers cross spread at discrete tick levels (sweeping 1 to 2 tick levels)
                let (is_buy, price, quantity) = {
                    let mut rng = rand::thread_rng();
                    let is_buy = rng.gen_bool(0.5);
                    let quantity = rng.gen_range(2..=25);
                    let tick_offset = rng.gen_range(1..=2) * tick_size;
                    let price = if is_buy {
                        mid + tick_offset
                    } else {
                        (mid - tick_offset).max(1)
                    };
                    (is_buy, price, quantity)
                };

                let req = PlaceOrderReq {
                    symbol: symbol.clone(),
                    side: if is_buy {
                        "BUY".to_string()
                    } else {
                        "SELL".to_string()
                    },
                    order_type: "LIMIT".to_string(),
                    price,
                    quantity,
                };

                if let Ok(resp) = client
                    .post(format!("{}/api/v1/orders", url))
                    .header("Authorization", format!("Bearer {}", taker.api_key))
                    .json(&req)
                    .send()
                    .await
                {
                    if resp.status().is_success() {
                        orders_placed.fetch_add(1, Ordering::Relaxed);
                        if let Ok(body) = resp.json::<PlaceOrderResp>().await {
                            if !body.trades.is_empty() {
                                trades_executed
                                    .fetch_add(body.trades.len() as u64, Ordering::Relaxed);
                            }
                        }
                    }
                }
            }
        });
    }

    // 6. Monitor & Dashboard Loop
    let start_time = std::time::Instant::now();
    while running.load(Ordering::Relaxed) {
        sleep(Duration::from_secs(300)).await;
        let elapsed = start_time.elapsed().as_secs();
        let mid = fair_price.load(Ordering::Relaxed);
        let placed = orders_placed.load(Ordering::Relaxed);
        let executed = trades_executed.load(Ordering::Relaxed);

        // Fetch Depth
        let depth_res = client
            .get(format!("{}/api/v1/orderbook/{}", config.url, config.symbol))
            .send()
            .await;

        let (best_bid, best_ask) = if let Ok(resp) = depth_res {
            if let Ok(depth) = resp.json::<DepthResp>().await {
                (
                    depth.bids.first().map(|p| p.price as f64 / 100.0),
                    depth.asks.first().map(|p| p.price as f64 / 100.0),
                )
            } else {
                (None, None)
            }
        } else {
            (None, None)
        };

        // Fetch latest 1s candle
        let now_sec = chrono::Utc::now().timestamp();
        let chart_res = client
            .get(format!(
                "{}/api/v1/chart/{}?start_ts={}&end_ts={}&interval=1s",
                config.url,
                config.symbol,
                now_sec - 10,
                now_sec
            ))
            .send()
            .await;

        let latest_candle_str = if let Ok(resp) = chart_res {
            if let Ok(candles) = resp.json::<Vec<CandleResp>>().await {
                if let Some(last) = candles.last() {
                    format!(
                        "Candle: O=${:.2} H=${:.2} L=${:.2} C=${:.2} Vol={}",
                        last.open, last.high, last.low, last.close, last.volume
                    )
                } else {
                    "No trades in last 10s".to_string()
                }
            } else {
                "-".to_string()
            }
        } else {
            "-".to_string()
        };

        let bid_str = best_bid
            .map(|b| format!("${:.2}", b))
            .unwrap_or_else(|| "none".to_string());
        let ask_str = best_ask
            .map(|a| format!("${:.2}", a))
            .unwrap_or_else(|| "none".to_string());

        println!(
            "[{:>3}s] Fair: ${:.2} | Best Bid: {} | Best Ask: {} | Orders: {:>5} | Trades: {:>4} | {}",
            elapsed,
            mid as f64 / 100.0,
            bid_str,
            ask_str,
            placed,
            executed,
            latest_candle_str
        );
    }

    println!("\n=======================================================");
    println!("  🏁 Market Maker Run Finished");
    println!(
        "  Total Orders Placed : {}",
        orders_placed.load(Ordering::Relaxed)
    );
    println!(
        "  Total Trades Filled : {}",
        trades_executed.load(Ordering::Relaxed)
    );
    println!("=======================================================");

    Ok(())
}

use sqlx::sqlite::{SqliteConnectOptions, SqlitePoolOptions};
use sqlx::{Pool, Sqlite};
use std::str::FromStr;
use std::time::Duration;

pub type DbPool = Pool<Sqlite>;

pub async fn create_pool(database_url: &str) -> Result<DbPool, sqlx::Error> {
    let connect_options = SqliteConnectOptions::from_str(database_url)?
        .create_if_missing(true)
        .busy_timeout(Duration::from_secs(5))
        .journal_mode(sqlx::sqlite::SqliteJournalMode::Wal)
        .synchronous(sqlx::sqlite::SqliteSynchronous::Normal)
        .foreign_keys(true);

    let pool = SqlitePoolOptions::new()
        .max_connections(20)
        .acquire_timeout(Duration::from_secs(5))
        .connect_with(connect_options)
        .await?;

    initialize_schema(&pool).await?;

    Ok(pool)
}

async fn initialize_schema(pool: &DbPool) -> Result<(), sqlx::Error> {
    // Execute DDL within transaction / connection
    sqlx::query(
        r#"
        CREATE TABLE IF NOT EXISTS users (
            id TEXT PRIMARY KEY NOT NULL,
            address TEXT UNIQUE,
            username TEXT UNIQUE NOT NULL,
            created_at INTEGER NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_users_address ON users (address);
        CREATE INDEX IF NOT EXISTS idx_users_username ON users (username);

        CREATE TABLE IF NOT EXISTS orders (
            id TEXT PRIMARY KEY NOT NULL,
            user_id TEXT NOT NULL,
            symbol TEXT NOT NULL,
            side TEXT NOT NULL,
            order_type TEXT NOT NULL,
            price INTEGER NOT NULL,
            quantity INTEGER NOT NULL,
            filled_quantity INTEGER NOT NULL DEFAULT 0,
            remaining_quantity INTEGER NOT NULL,
            status TEXT NOT NULL,
            created_at INTEGER NOT NULL,
            updated_at INTEGER NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_orders_matching 
            ON orders (symbol, side, status, price, created_at);

        CREATE INDEX IF NOT EXISTS idx_orders_symbol_status
            ON orders (symbol, status);

        CREATE INDEX IF NOT EXISTS idx_orders_user_id
            ON orders (user_id);

        CREATE TABLE IF NOT EXISTS trades (
            id TEXT PRIMARY KEY NOT NULL,
            symbol TEXT NOT NULL,
            buy_order_id TEXT NOT NULL,
            sell_order_id TEXT NOT NULL,
            buyer_user_id TEXT NOT NULL,
            seller_user_id TEXT NOT NULL,
            price INTEGER NOT NULL,
            quantity INTEGER NOT NULL,
            taker_side TEXT NOT NULL,
            created_at INTEGER NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_trades_symbol_created 
            ON trades (symbol, created_at DESC);

        CREATE TABLE IF NOT EXISTS positions (
            id TEXT PRIMARY KEY NOT NULL,
            user_id TEXT NOT NULL,
            symbol TEXT NOT NULL,
            side TEXT NOT NULL,
            quantity INTEGER NOT NULL,
            entry_price INTEGER NOT NULL,
            realized_pnl INTEGER NOT NULL DEFAULT 0,
            closed_quantity INTEGER NOT NULL DEFAULT 0,
            total_exit_value INTEGER NOT NULL DEFAULT 0,
            created_at INTEGER NOT NULL,
            updated_at INTEGER NOT NULL,
            UNIQUE(user_id, symbol)
        );

        CREATE INDEX IF NOT EXISTS idx_positions_user_id ON positions (user_id);
        CREATE INDEX IF NOT EXISTS idx_positions_user_symbol ON positions (user_id, symbol);

        CREATE TABLE IF NOT EXISTS position_history (
            id TEXT PRIMARY KEY NOT NULL,
            user_id TEXT NOT NULL,
            symbol TEXT NOT NULL,
            side TEXT NOT NULL,
            quantity INTEGER NOT NULL,
            entry_price INTEGER NOT NULL,
            exit_price INTEGER NOT NULL,
            realized_pnl INTEGER NOT NULL,
            created_at INTEGER NOT NULL,
            closed_at INTEGER NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_pos_hist_user_closed ON position_history (user_id, closed_at DESC);
        CREATE INDEX IF NOT EXISTS idx_pos_hist_user_symbol ON position_history (user_id, symbol, closed_at DESC);

        CREATE TABLE IF NOT EXISTS candles (
            symbol TEXT NOT NULL,
            resolution TEXT NOT NULL,
            bucket_time INTEGER NOT NULL,
            open INTEGER NOT NULL,
            high INTEGER NOT NULL,
            low INTEGER NOT NULL,
            close INTEGER NOT NULL,
            volume INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (symbol, resolution, bucket_time)
        );

        CREATE INDEX IF NOT EXISTS idx_candles_lookup 
            ON candles (symbol, resolution, bucket_time ASC);

        CREATE INDEX IF NOT EXISTS idx_candles_retention 
            ON candles (resolution, bucket_time ASC);
        "#,
    )
    .execute(pool)
    .await?;

    Ok(())
}

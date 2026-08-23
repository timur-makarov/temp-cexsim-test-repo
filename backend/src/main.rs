use market::config::Config;
use market::create_app;
use market::platform::database::create_pool;
use std::net::SocketAddr;
use tracing_subscriber::{layer::SubscriberExt, util::SubscriberInitExt};

#[tokio::main]
async fn main() -> Result<(), Box<dyn std::error::Error>> {
    tracing_subscriber::registry()
        .with(
            tracing_subscriber::EnvFilter::try_from_default_env()
                .unwrap_or_else(|_| "market=debug,tower_http=debug".into()),
        )
        .with(tracing_subscriber::fmt::layer())
        .init();

    let config = Config::from_env();
    tracing::info!("Initializing database at {}", config.database_url);

    let pool = create_pool(&config.database_url).await?;
    let app = create_app(pool);

    let addr = SocketAddr::new(config.host.parse()?, config.port);
    tracing::info!("🚀 Server running at http://{}", addr);
    tracing::info!("📚 Swagger UI available at http://{}/swagger-ui/", addr);

    let listener = tokio::net::TcpListener::bind(addr).await?;
    axum::serve(listener, app).await?;

    Ok(())
}

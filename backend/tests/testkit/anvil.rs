use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::Arc;
use std::time::Duration;
use tokio::sync::OnceCell;
use tracing::info;

use market::config::ContractAddresses;
use market::domains::prediction_market::BlockchainClient;

static ANVIL_INSTANCE: OnceCell<Arc<AnvilTestServer>> = OnceCell::const_new();

#[allow(dead_code)]
pub struct AnvilTestServer {
    pub rpc_url: String,
    pub chain_id: u64,
    pub addresses: ContractAddresses,
    pub operator_private_key: String,
    pub operator_address: String,
    pub blockchain_client: BlockchainClient,
    _child: Option<Child>,
}

impl Drop for AnvilTestServer {
    fn drop(&mut self) {
        if let Some(mut child) = self._child.take() {
            let _ = child.kill();
            let _ = child.wait();
        }
    }
}

impl AnvilTestServer {
    /// Retrieve or initialize the shared Anvil test server and deployed contracts
    pub async fn get_or_init() -> Arc<Self> {
        ANVIL_INSTANCE
            .get_or_init(|| async {
                Arc::new(
                    Self::start()
                        .await
                        .expect("Failed to start Anvil test server and deploy contracts"),
                )
            })
            .await
            .clone()
    }

    /// Start a new Anvil instance (or connect to running one) and deploy contracts
    pub async fn start() -> Result<Self, Box<dyn std::error::Error + Send + Sync>> {
        let anvil_bin = find_foundry_bin("anvil").unwrap_or_else(|| "anvil".to_string());
        let forge_bin = find_foundry_bin("forge").unwrap_or_else(|| "forge".to_string());

        let operator_private_key =
            "0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80".to_string();
        let operator_address = "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266".to_string();
        let chain_id = 31337u64;

        let port = 8545;
        let rpc_url = std::env::var("POLYGON_RPC_URL")
            .unwrap_or_else(|_| format!("http://127.0.0.1:{}", port));

        // Check if an RPC node is already responsive
        let (child, effective_rpc) = if is_rpc_live(&rpc_url).await {
            info!("Connected to existing RPC node at {}", rpc_url);
            (None, rpc_url)
        } else {
            info!("Spawning Anvil process on port {}...", port);
            let child = Command::new(&anvil_bin)
                .args(["--port", &port.to_string(), "--chain-id", "31337", "--silent"])
                .stdout(Stdio::null())
                .stderr(Stdio::null())
                .spawn()
                .map_err(|e| format!("Failed to spawn anvil ({:?}): {}", anvil_bin, e))?;

            let url = format!("http://127.0.0.1:{}", port);

            // Wait for anvil to be responsive
            let mut ready = false;
            for _ in 0..50 {
                tokio::time::sleep(Duration::from_millis(100)).await;
                if is_rpc_live(&url).await {
                    ready = true;
                    break;
                }
            }

            if !ready {
                return Err("Timed out waiting for Anvil node to become ready".into());
            }

            (Some(child), url)
        };

        // Deploy contracts via scripts/deploy.sh or forge script
        let workspace_root = find_workspace_root().unwrap_or_else(|| PathBuf::from("."));
        let deploy_script = workspace_root.join("scripts").join("deploy.sh");
        let contracts_dir = workspace_root.join("contracts");

        if deploy_script.exists() {
            info!("Executing {}...", deploy_script.display());
            let status = Command::new("sh")
                .arg(&deploy_script)
                .env("POLYGON_RPC_URL", &effective_rpc)
                .env("OPERATOR_PRIVATE_KEY", &operator_private_key)
                .env("OPERATOR_ADDR", &operator_address)
                .current_dir(&workspace_root)
                .status()
                .map_err(|e| format!("Failed to run deploy.sh: {}", e))?;

            if !status.success() {
                return Err("scripts/deploy.sh failed".into());
            }
        } else {
            info!("Executing forge script in {}...", contracts_dir.display());
            let status = Command::new(&forge_bin)
                .args([
                    "script",
                    "script/DeployFullStack.s.sol:DeployFullStackScript",
                    "--rpc-url",
                    &effective_rpc,
                    "--broadcast",
                    "--private-key",
                    &operator_private_key,
                    "--sig",
                    "run(address)",
                    &operator_address,
                ])
                .current_dir(&contracts_dir)
                .status()
                .map_err(|e| format!("Failed to run forge script: {}", e))?;

            if !status.success() {
                return Err("forge script DeployFullStack.s.sol failed".into());
            }
        }

        // Load deployed addresses
        let addr_path = contracts_dir.join("addresses.json");
        let addr_content = std::fs::read_to_string(&addr_path)
            .map_err(|e| format!("Failed to read {}: {}", addr_path.display(), e))?;
        let addresses: ContractAddresses = serde_json::from_str(&addr_content)
            .map_err(|e| format!("Failed to parse addresses.json: {}", e))?;

        let blockchain_client = BlockchainClient::new(
            effective_rpc.clone(),
            addresses.ctf_exchange.clone(),
            addresses.makar_coin.clone(),
            operator_private_key.clone(),
            chain_id,
        );

        Ok(Self {
            rpc_url: effective_rpc,
            chain_id,
            addresses,
            operator_private_key,
            operator_address,
            blockchain_client,
            _child: child,
        })
    }
}

/// Spawns an in-memory test server connected to the live Anvil node and deployed contracts
pub async fn spawn_test_server_with_anvil() -> (String, Arc<AnvilTestServer>, sqlx::Pool<sqlx::Sqlite>) {
    let anvil = AnvilTestServer::get_or_init().await;

    // Ensure environment variables point to live anvil node and addresses
    std::env::set_var("POLYGON_RPC_URL", &anvil.rpc_url);
    std::env::set_var("POLYGON_CHAIN_ID", anvil.chain_id.to_string());
    std::env::set_var("OPERATOR_PRIVATE_KEY", &anvil.operator_private_key);
    std::env::set_var("CTF_EXCHANGE_ADDRESS", &anvil.addresses.ctf_exchange);
    std::env::set_var("MAKAR_COIN_ADDRESS", &anvil.addresses.makar_coin);
    std::env::set_var("TEST_ORACLE_ADDRESS", &anvil.addresses.test_oracle);
    std::env::set_var("CONDITIONAL_TOKENS_ADDRESS", &anvil.addresses.conditional_tokens);
    std::env::set_var("ACCOUNT_FACTORY_ADDRESS", &anvil.addresses.account_factory);

    let pool = market::platform::database::create_pool("sqlite::memory:")
        .await
        .expect("Failed to create in-memory sqlite pool");

    let app = market::create_app(pool.clone());
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0")
        .await
        .expect("Failed to bind ephemeral listener");
    let addr = listener.local_addr().expect("Failed to get local addr");

    tokio::spawn(async move {
        axum::serve(listener, app).await.unwrap();
    });

    // Small delay to ensure tables and market links initialize
    tokio::time::sleep(Duration::from_millis(50)).await;

    (format!("http://{}", addr), anvil, pool)
}


async fn is_rpc_live(url: &str) -> bool {
    let client = reqwest::Client::builder()
        .timeout(Duration::from_millis(500))
        .build()
        .unwrap_or_default();

    let body = serde_json::json!({
        "jsonrpc": "2.0",
        "method": "eth_blockNumber",
        "params": [],
        "id": 1
    });

    client
        .post(url)
        .json(&body)
        .send()
        .await
        .map(|r| r.status().is_success())
        .unwrap_or(false)
}

fn find_foundry_bin(bin_name: &str) -> Option<String> {
    // 1. Check if bin is already in PATH
    if let Ok(output) = Command::new("which").arg(bin_name).output() {
        if output.status.success() {
            let path_str = String::from_utf8_lossy(&output.stdout).trim().to_string();
            if !path_str.is_empty() {
                return Some(path_str);
            }
        }
    }

    // 2. Check ~/.foundry/bin
    if let Some(home) = std::env::var_os("HOME") {
        let p = Path::new(&home).join(".foundry").join("bin").join(bin_name);
        if p.exists() {
            return Some(p.to_string_lossy().to_string());
        }
    }

    // 3. Check fallback common locations
    for base in &["/Users/makar/.foundry/bin", "/root/.foundry/bin", "/usr/local/bin"] {
        let p = Path::new(base).join(bin_name);
        if p.exists() {
            return Some(p.to_string_lossy().to_string());
        }
    }

    None
}

fn find_workspace_root() -> Option<PathBuf> {
    let mut curr = std::env::current_dir().ok()?;
    for _ in 0..5 {
        if curr.join("contracts").exists() && curr.join("Cargo.toml").exists() {
            return Some(curr);
        }
        if !curr.pop() {
            break;
        }
    }
    None
}

use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, OnceLock};
use std::time::Duration;
use tokio::sync::OnceCell;
use tracing::info;

use market::config::ContractAddresses;
use market::domains::prediction_market::BlockchainClient;

/// The value of `OPERATOR_API_KEY` the harness sets for the test server; tests read it from the env.
const TEST_OPERATOR_API_KEY: &str = "test-operator-key";

static ANVIL_INSTANCE: OnceCell<Arc<AnvilTestServer>> = OnceCell::const_new();

#[allow(dead_code)]
pub struct AnvilTestServer {
    pub rpc_url: String,
    pub chain_id: u64,
    pub addresses: ContractAddresses,
    pub operator_private_key: String,
    pub operator_address: String,
    pub blockchain_client: BlockchainClient,
    /// Temporary directory holding this chain's copy of `contracts/` (with its addresses.json).
    pub work_dir: PathBuf,
    _child: Option<Child>,
}

impl Drop for AnvilTestServer {
    fn drop(&mut self) {
        if let Some(mut child) = self._child.take() {
            let _ = child.kill();
            let _ = child.wait();
        }
        let _ = std::fs::remove_dir_all(&self.work_dir);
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

        // A node given by POLYGON_RPC_URL is used as is. Otherwise anvil gets a port the OS says is free.
        let (child, effective_rpc) = match external_rpc_url() {
            Some(url) => {
                info!("Using RPC node from POLYGON_RPC_URL at {}", url);
                (None, url.clone())
            }
            None => {
                let mut last_err = String::new();
                let mut started = None;
                for _ in 0..3 {
                    let port = free_port()?;
                    let url = format!("http://127.0.0.1:{}", port);
                    info!("Spawning Anvil process on port {}...", port);
                    let mut child = Command::new(&anvil_bin)
                        .args([
                            "--port",
                            &port.to_string(),
                            "--chain-id",
                            "31337",
                            "--silent",
                        ])
                        .stdout(Stdio::null())
                        .stderr(Stdio::null())
                        .spawn()
                        .map_err(|e| format!("Failed to spawn anvil ({:?}): {}", anvil_bin, e))?;

                    let mut ready = false;
                    for _ in 0..50 {
                        tokio::time::sleep(Duration::from_millis(100)).await;
                        if matches!(child.try_wait(), Ok(Some(_))) {
                            break; // anvil exited, e.g. the port was taken in the meantime
                        }
                        if is_rpc_live(&url).await {
                            ready = true;
                            break;
                        }
                    }
                    if ready {
                        started = Some((child, url));
                        break;
                    }
                    let _ = child.kill();
                    let _ = child.wait();
                    last_err = format!("Anvil did not become ready on {}", url);
                }
                let (child, url) = started.ok_or(last_err)?;
                (Some(child), url)
            }
        };

        // Deploy from a private copy of contracts/ so the forge script's addresses.json
        // lands outside the tracked tree.
        let contracts_src = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("..")
            .join("contracts");
        let work_dir = unique_temp_dir()?;
        let contracts_dir = work_dir.join("contracts");
        copy_dir(&contracts_src, &contracts_dir)
            .map_err(|e| format!("Failed to copy contracts/: {}", e))?;

        info!("Executing forge script in {}...", contracts_dir.display());
        let output = Command::new(&forge_bin)
            .args([
                "script",
                "script/DeployFullStack.s.sol:DeployFullStackScript",
                "--rpc-url",
                &effective_rpc,
                "--broadcast",
                // One transaction at a time: forge's parallel sends can leave nonce gaps that hang it.
                "--slow",
                "--private-key",
                &operator_private_key,
                "--sig",
                "run(address)",
                &operator_address,
            ])
            .current_dir(&contracts_dir)
            .output()
            .map_err(|e| format!("Failed to run forge script: {}", e))?;
        if !output.status.success() {
            return Err(format!(
                "forge script DeployFullStack.s.sol failed:\n{}\n{}",
                String::from_utf8_lossy(&output.stdout),
                String::from_utf8_lossy(&output.stderr)
            )
            .into());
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
            work_dir,
            _child: child,
        })
    }
}

/// Spawns an in-memory test server connected to the live Anvil node and deployed contracts
pub async fn spawn_test_server_with_anvil(
) -> (String, Arc<AnvilTestServer>, sqlx::Pool<sqlx::Sqlite>) {
    let anvil = AnvilTestServer::get_or_init().await;

    // The app reads contract addresses from `contracts/addresses.json` relative to the
    // working directory and prefers them over env vars; point it at this chain's copy.
    std::env::set_current_dir(&anvil.work_dir).expect("Failed to enter harness work dir");

    // Ensure environment variables point to live anvil node and addresses
    std::env::set_var("POLYGON_RPC_URL", &anvil.rpc_url);
    std::env::set_var("POLYGON_CHAIN_ID", anvil.chain_id.to_string());
    std::env::set_var("OPERATOR_PRIVATE_KEY", &anvil.operator_private_key);
    std::env::set_var("CTF_EXCHANGE_ADDRESS", &anvil.addresses.ctf_exchange);
    std::env::set_var("MAKAR_COIN_ADDRESS", &anvil.addresses.makar_coin);
    std::env::set_var("TEST_ORACLE_ADDRESS", &anvil.addresses.test_oracle);
    std::env::set_var(
        "CONDITIONAL_TOKENS_ADDRESS",
        &anvil.addresses.conditional_tokens,
    );
    std::env::set_var("ACCOUNT_FACTORY_ADDRESS", &anvil.addresses.account_factory);
    std::env::set_var("OPERATOR_API_KEY", TEST_OPERATOR_API_KEY);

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
    for base in &[
        "/Users/makar/.foundry/bin",
        "/root/.foundry/bin",
        "/usr/local/bin",
    ] {
        let p = Path::new(base).join(bin_name);
        if p.exists() {
            return Some(p.to_string_lossy().to_string());
        }
    }

    None
}

/// POLYGON_RPC_URL as it was before this harness exported its own node into the env.
fn external_rpc_url() -> &'static Option<String> {
    static EXTERNAL: OnceLock<Option<String>> = OnceLock::new();
    EXTERNAL.get_or_init(|| std::env::var("POLYGON_RPC_URL").ok())
}

fn free_port() -> Result<u16, Box<dyn std::error::Error + Send + Sync>> {
    let listener = std::net::TcpListener::bind("127.0.0.1:0")?;
    Ok(listener.local_addr()?.port())
}

fn unique_temp_dir() -> Result<PathBuf, Box<dyn std::error::Error + Send + Sync>> {
    static COUNTER: AtomicU64 = AtomicU64::new(0);
    let dir = std::env::temp_dir().join(format!(
        "market-e2e-{}-{}",
        std::process::id(),
        COUNTER.fetch_add(1, Ordering::SeqCst)
    ));
    let _ = std::fs::remove_dir_all(&dir);
    std::fs::create_dir_all(&dir)?;
    Ok(dir)
}

/// Recursive copy; skips `broadcast/` and any `.git` entries.
fn copy_dir(src: &Path, dst: &Path) -> std::io::Result<()> {
    std::fs::create_dir_all(dst)?;
    for entry in std::fs::read_dir(src)? {
        let entry = entry?;
        let name = entry.file_name();
        if name == "broadcast" || name == ".git" {
            continue;
        }
        let to = dst.join(&name);
        if entry.file_type()?.is_dir() {
            copy_dir(&entry.path(), &to)?;
        } else {
            std::fs::copy(entry.path(), &to)?;
        }
    }
    Ok(())
}

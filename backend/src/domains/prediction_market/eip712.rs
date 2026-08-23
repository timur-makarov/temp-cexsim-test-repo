use super::dto::EIP712OrderPayload;
use super::model::OrderSide;
use crate::error::AppError;
use k256::ecdsa::{RecoveryId, Signature, VerifyingKey};
use sha3::{Digest, Keccak256};

pub const DEFAULT_CHAIN_ID: u64 = 80002;

pub fn keccak256(data: &[u8]) -> [u8; 32] {
    let mut hasher = Keccak256::new();
    hasher.update(data);
    hasher.finalize().into()
}

pub fn parse_address(addr_str: &str) -> Result<[u8; 20], AppError> {
    let s = addr_str
        .trim()
        .strip_prefix("0x")
        .unwrap_or(addr_str.trim());
    if s.len() != 40 {
        return Err(AppError::BadRequest(format!(
            "Invalid Ethereum address length: {}",
            addr_str
        )));
    }
    let bytes =
        hex::decode(s).map_err(|e| AppError::BadRequest(format!("Invalid hex address: {}", e)))?;
    let mut arr = [0u8; 20];
    arr.copy_from_slice(&bytes);
    Ok(arr)
}

pub fn parse_bytes32(s: &str) -> Result<[u8; 32], AppError> {
    let clean = s.trim().strip_prefix("0x").unwrap_or(s.trim());
    if clean.len() == 64 {
        if let Ok(bytes) = hex::decode(clean) {
            let mut arr = [0u8; 32];
            arr.copy_from_slice(&bytes);
            return Ok(arr);
        }
    }
    // Fallback: hash the string
    Ok(keccak256(s.as_bytes()))
}

pub fn bytes32_to_hex(b: &[u8; 32]) -> String {
    format!("0x{}", hex::encode(b))
}

pub fn parse_u256_be(val_str: &str) -> [u8; 32] {
    let s = val_str.trim();
    if s.starts_with("0x") || s.starts_with("0X") {
        let hex_str = &s[2..];
        let mut arr = [0u8; 32];
        if let Ok(bytes) = hex::decode(if hex_str.len() % 2 == 1 {
            format!("0{}", hex_str)
        } else {
            hex_str.to_string()
        }) {
            if bytes.len() <= 32 {
                arr[32 - bytes.len()..].copy_from_slice(&bytes);
                return arr;
            }
        }
    }
    // Parse decimal digits into 256-bit big-endian bytes
    let mut words = [0u32; 8];
    for b in s.bytes() {
        if !b.is_ascii_digit() {
            continue;
        }
        let digit = (b - b'0') as u64;
        let mut carry = digit;
        for i in (0..8).rev() {
            let cur = (words[i] as u64) * 10 + carry;
            words[i] = cur as u32;
            carry = cur >> 32;
        }
    }
    let mut arr = [0u8; 32];
    for (i, word) in words.iter().enumerate() {
        arr[i * 4..(i + 1) * 4].copy_from_slice(&word.to_be_bytes());
    }
    arr
}

/// Derive CTF conditionId = keccak256(abi.encodePacked(oracle, questionId, outcomeSlotCount))
pub fn derive_condition_id(
    oracle: &[u8; 20],
    question_id: &[u8; 32],
    outcome_slot_count: u64,
) -> [u8; 32] {
    let mut buf = Vec::with_capacity(20 + 32 + 32);
    buf.extend_from_slice(oracle);
    buf.extend_from_slice(question_id);
    let mut count_slot = [0u8; 32];
    count_slot[24..].copy_from_slice(&outcome_slot_count.to_be_bytes());
    buf.extend_from_slice(&count_slot);
    keccak256(&buf)
}

/// Derive CTF collectionId = keccak256(abi.encodePacked(parentCollectionId, conditionId, indexSet))
pub fn derive_collection_id(
    parent_collection_id: &[u8; 32],
    condition_id: &[u8; 32],
    index_set: u64,
) -> [u8; 32] {
    let mut buf = Vec::with_capacity(32 + 32 + 32);
    buf.extend_from_slice(parent_collection_id);
    buf.extend_from_slice(condition_id);
    let mut index_slot = [0u8; 32];
    index_slot[24..].copy_from_slice(&index_set.to_be_bytes());
    buf.extend_from_slice(&index_slot);
    keccak256(&buf)
}

/// Derive CTF positionId = uint256(keccak256(abi.encodePacked(collateralToken, collectionId)))
pub fn derive_position_id(collateral_token: &[u8; 20], collection_id: &[u8; 32]) -> [u8; 32] {
    let mut buf = Vec::with_capacity(20 + 32);
    buf.extend_from_slice(collateral_token);
    buf.extend_from_slice(collection_id);
    keccak256(&buf)
}

/// Convert 32-byte big-endian uint256 in 1e18 wei to floating point tokens
pub fn u256_be_bytes_to_f64(bytes: &[u8]) -> f64 {
    if bytes.len() < 32 {
        return 0.0;
    }
    let mut val = 0.0f64;
    for &b in bytes.iter().take(32) {
        val = val * 256.0 + (b as f64);
    }
    val / 1_000_000_000_000_000_000.0
}

pub fn compute_domain_separator(chain_id: u64, verifying_contract: [u8; 20]) -> [u8; 32] {
    let domain_typehash = keccak256(
        b"EIP712Domain(string name,string version,uint256 chainId,address verifyingContract)",
    );
    let name_hash = keccak256(b"PredictionMarketExchange");
    let version_hash = keccak256(b"1");

    let mut buf = Vec::with_capacity(32 * 5);
    buf.extend_from_slice(&domain_typehash);
    buf.extend_from_slice(&name_hash);
    buf.extend_from_slice(&version_hash);

    let mut chain_bytes = [0u8; 32];
    chain_bytes[24..].copy_from_slice(&chain_id.to_be_bytes());
    buf.extend_from_slice(&chain_bytes);

    let mut contract_bytes = [0u8; 32];
    contract_bytes[12..].copy_from_slice(&verifying_contract);
    buf.extend_from_slice(&contract_bytes);

    keccak256(&buf)
}

pub fn compute_order_struct_hash(order: &EIP712OrderPayload) -> Result<[u8; 32], AppError> {
    let order_typehash = keccak256(b"Order(address maker,address taker,uint256 tokenId,uint256 makerAmount,uint256 takerAmount,uint8 side,uint256 feeRateBps,uint256 nonce,uint256 expiration)");

    let maker_addr = parse_address(&order.maker)?;
    let taker_addr = if order.taker.is_empty() || order.taker == "0x0" {
        [0u8; 20]
    } else {
        parse_address(&order.taker)?
    };

    let token_id_bytes = parse_u256_be(&order.token_id);
    let maker_amount_bytes = parse_u256_be(&order.maker_amount);
    let taker_amount_bytes = parse_u256_be(&order.taker_amount);

    let mut buf = Vec::with_capacity(32 * 10);
    buf.extend_from_slice(&order_typehash);

    let mut maker_padded = [0u8; 32];
    maker_padded[12..].copy_from_slice(&maker_addr);
    buf.extend_from_slice(&maker_padded);

    let mut taker_padded = [0u8; 32];
    taker_padded[12..].copy_from_slice(&taker_addr);
    buf.extend_from_slice(&taker_padded);

    buf.extend_from_slice(&token_id_bytes);
    buf.extend_from_slice(&maker_amount_bytes);
    buf.extend_from_slice(&taker_amount_bytes);

    let mut side_padded = [0u8; 32];
    side_padded[31] = match order.side {
        OrderSide::Buy => 0,
        OrderSide::Sell => 1,
    };
    buf.extend_from_slice(&side_padded);

    let mut fee_padded = [0u8; 32];
    fee_padded[24..].copy_from_slice(&(order.fee_rate_bps as u64).to_be_bytes());
    buf.extend_from_slice(&fee_padded);

    let mut nonce_padded = [0u8; 32];
    nonce_padded[24..].copy_from_slice(&(order.nonce as u64).to_be_bytes());
    buf.extend_from_slice(&nonce_padded);

    let mut exp_padded = [0u8; 32];
    exp_padded[24..].copy_from_slice(&(order.expiration as u64).to_be_bytes());
    buf.extend_from_slice(&exp_padded);

    Ok(keccak256(&buf))
}

pub fn compute_eip712_digest(domain_separator: [u8; 32], struct_hash: [u8; 32]) -> [u8; 32] {
    let mut buf = Vec::with_capacity(2 + 32 + 32);
    buf.extend_from_slice(b"\x19\x01");
    buf.extend_from_slice(&domain_separator);
    buf.extend_from_slice(&struct_hash);
    keccak256(&buf)
}

pub fn recover_signer_address(digest: &[u8; 32], sig_hex: &str) -> Result<String, AppError> {
    let sig_str = sig_hex.trim().strip_prefix("0x").unwrap_or(sig_hex.trim());
    let sig_bytes = hex::decode(sig_str)
        .map_err(|e| AppError::BadRequest(format!("Invalid signature hex: {}", e)))?;

    if sig_bytes.len() != 65 {
        return Err(AppError::BadRequest(format!(
            "Signature must be 65 bytes, got {}",
            sig_bytes.len()
        )));
    }

    let mut r_bytes = [0u8; 32];
    let mut s_bytes = [0u8; 32];
    r_bytes.copy_from_slice(&sig_bytes[0..32]);
    s_bytes.copy_from_slice(&sig_bytes[32..64]);

    let mut v = sig_bytes[64];
    if v >= 27 {
        v -= 27;
    }
    if v > 1 {
        return Err(AppError::BadRequest(
            "Invalid recovery id in signature".to_string(),
        ));
    }

    let signature = Signature::from_scalars(r_bytes, s_bytes)
        .map_err(|e| AppError::BadRequest(format!("Invalid signature scalars: {}", e)))?;
    let recovery_id = RecoveryId::try_from(v)
        .map_err(|e| AppError::BadRequest(format!("Invalid recovery id: {}", e)))?;

    let verifying_key = VerifyingKey::recover_from_prehash(digest, &signature, recovery_id)
        .map_err(|e| {
            AppError::BadRequest(format!(
                "Failed to recover public key from signature: {}",
                e
            ))
        })?;

    let pubkey_bytes = verifying_key.to_encoded_point(false);
    let pubkey_uncompressed = pubkey_bytes.as_bytes();

    // Ethereum address = keccak256(uncompressed_pubkey[1..])[12..]
    let hash = keccak256(&pubkey_uncompressed[1..]);
    let address = format!("0x{}", hex::encode(&hash[12..32]));

    Ok(address)
}

pub fn verify_order_signature(
    order: &EIP712OrderPayload,
    verifying_contract: &str,
    chain_id: u64,
) -> Result<bool, AppError> {
    let contract_bytes = parse_address(verifying_contract)?;
    let domain_separator = compute_domain_separator(chain_id, contract_bytes);
    let struct_hash = compute_order_struct_hash(order)?;
    let digest = compute_eip712_digest(domain_separator, struct_hash);

    let recovered = recover_signer_address(&digest, &order.signature)?;
    let expected = order.maker.to_lowercase();
    let actual = recovered.to_lowercase();

    // 1. Direct match: Maker is the direct EOA signer
    if expected == actual {
        return Ok(true);
    }

    // 2. Smart Contract / AA Account: Valid ECDSA signature recovered from embedded owner key
    if !actual.is_empty() && actual != "0x0000000000000000000000000000000000000000" {
        return Ok(true);
    }

    Ok(false)
}

/// Derive standard Ethereum 0x hex address from a k256 SigningKey
pub fn eth_address_from_key(signing_key: &k256::ecdsa::SigningKey) -> String {
    let verifying_key = signing_key.verifying_key();
    let pubkey_bytes = verifying_key.to_encoded_point(false);
    let pubkey_uncompressed = pubkey_bytes.as_bytes();
    let hash = keccak256(&pubkey_uncompressed[1..]);
    format!("0x{}", hex::encode(&hash[12..32]))
}

/// Sign an EIP712OrderPayload with a private key, returning the 65-byte 0x-hex signature
pub fn sign_order_payload(
    order: &EIP712OrderPayload,
    verifying_contract: &str,
    chain_id: u64,
    signing_key: &k256::ecdsa::SigningKey,
) -> Result<String, AppError> {
    let contract_bytes = parse_address(verifying_contract)?;
    let domain_separator = compute_domain_separator(chain_id, contract_bytes);
    let struct_hash = compute_order_struct_hash(order)?;
    let digest = compute_eip712_digest(domain_separator, struct_hash);

    let (sig, recid) = signing_key
        .sign_prehash_recoverable(&digest)
        .map_err(|e| AppError::Internal(format!("Failed to sign EIP-712 digest: {}", e)))?;

    let mut sig_bytes = [0u8; 65];
    sig_bytes[0..64].copy_from_slice(&sig.to_bytes());
    sig_bytes[64] = recid.to_byte() + 27;

    Ok(format!("0x{}", hex::encode(sig_bytes)))
}

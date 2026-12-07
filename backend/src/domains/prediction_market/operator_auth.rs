//! Operator authentication for the endpoints that resolve a market.
//!
//! The caller proves it is the operator with the header `X-Operator-Key`, whose value must equal the
//! environment variable `OPERATOR_API_KEY`. The variable is read on each request. When it is unset or
//! empty nobody can resolve (403).

use axum::{extract::FromRequestParts, http::request::Parts};
use sha3::{Digest, Sha3_256};

use crate::error::AppError;

pub const OPERATOR_KEY_HEADER: &str = "X-Operator-Key";
pub const OPERATOR_KEY_ENV: &str = "OPERATOR_API_KEY";

/// Proof that the request carried the operator key. Take it as a handler argument before the body.
pub struct OperatorAuth;

impl<S: Send + Sync> FromRequestParts<S> for OperatorAuth {
    type Rejection = AppError;

    fn from_request_parts(
        parts: &mut Parts,
        _state: &S,
    ) -> impl std::future::Future<Output = Result<Self, Self::Rejection>> + Send {
        let expected = std::env::var(OPERATOR_KEY_ENV).unwrap_or_default();
        let provided = parts
            .headers
            .get(OPERATOR_KEY_HEADER)
            .map(axum::http::HeaderValue::as_bytes);
        std::future::ready(check_operator_key(&expected, provided).map(|()| Self))
    }
}

fn check_operator_key(expected: &str, provided: Option<&[u8]>) -> Result<(), AppError> {
    if expected.is_empty() {
        return Err(AppError::Forbidden(
            "resolving is disabled: OPERATOR_API_KEY is not set".to_string(),
        ));
    }
    match provided {
        Some(p) if constant_time_eq(expected.as_bytes(), p) => Ok(()),
        _ => Err(AppError::Unauthorized(
            "missing or invalid X-Operator-Key".to_string(),
        )),
    }
}

/// Compares two byte strings without an early exit: both are hashed to a fixed length first, so the
/// time taken does not depend on where they differ or on the length of the secret.
fn constant_time_eq(a: &[u8], b: &[u8]) -> bool {
    let ha = Sha3_256::digest(a);
    let hb = Sha3_256::digest(b);
    ha.iter()
        .zip(hb.iter())
        .fold(0u8, |acc, (x, y)| acc | (x ^ y))
        == 0
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn unset_key_is_forbidden() {
        assert!(matches!(
            check_operator_key("", Some(b"x")),
            Err(AppError::Forbidden(_))
        ));
    }

    #[test]
    fn wrong_or_missing_is_unauthorized() {
        assert!(matches!(
            check_operator_key("k", None),
            Err(AppError::Unauthorized(_))
        ));
        assert!(matches!(
            check_operator_key("k", Some(b"j")),
            Err(AppError::Unauthorized(_))
        ));
        assert!(check_operator_key("k", Some(b"k")).is_ok());
    }
}

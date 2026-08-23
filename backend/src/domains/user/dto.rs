use super::model::User;
use crate::error::AppError;
use serde::{Deserialize, Serialize};
use utoipa::ToSchema;

#[derive(Debug, Clone, Serialize, Deserialize, ToSchema)]
pub struct CreateUserRequest {
    /// Desired username (3-50 alphanumeric characters)
    #[schema(example = "trader_alice")]
    pub username: String,
    /// Optional Ethereum address (0x...)
    #[schema(example = "0x71C8405786C10B7f8C41d227eb0F6FcbA15a5fC2")]
    pub address: Option<String>,
}

impl CreateUserRequest {
    pub fn validate(&self) -> Result<(), AppError> {
        let name = self.username.trim();
        if name.is_empty() {
            return Err(AppError::BadRequest("Username cannot be empty".to_string()));
        }
        if name.len() < 3 || name.len() > 50 {
            return Err(AppError::BadRequest(
                "Username must be between 3 and 50 characters".to_string(),
            ));
        }
        Ok(())
    }
}

#[derive(Debug, Clone, Serialize, Deserialize, ToSchema)]
pub struct UserResponse {
    pub id: String,
    pub address: Option<String>,
    pub username: String,
    pub created_at: i64,
}

impl From<User> for UserResponse {
    fn from(u: User) -> Self {
        Self {
            id: u.id,
            address: u.address,
            username: u.username,
            created_at: u.created_at,
        }
    }
}

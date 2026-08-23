use super::dto::{CreateUserRequest, UserResponse};
use super::model::User;
use super::repo::UserRepository;
use crate::error::AppError;
use chrono::Utc;
use std::sync::Arc;
use uuid::Uuid;

#[derive(Clone)]
pub struct UserService {
    repo: Arc<UserRepository>,
}

impl UserService {
    pub fn new(repo: Arc<UserRepository>) -> Self {
        Self { repo }
    }

    pub async fn create_user(&self, req: CreateUserRequest) -> Result<UserResponse, AppError> {
        req.validate()?;

        let username = req.username.trim().to_string();

        if self.repo.find_by_username(&username).await?.is_some() {
            return Err(AppError::Conflict(format!(
                "User with username '{}' already exists",
                username
            )));
        }

        let address = req.address.as_deref().map(|a| a.trim().to_lowercase());
        if let Some(ref addr) = address {
            if self.repo.find_by_address(addr).await?.is_some() {
                return Err(AppError::Conflict(format!(
                    "User with address '{}' already exists",
                    addr
                )));
            }
        }

        let user = User {
            id: Uuid::new_v4().to_string(),
            address,
            username,
            created_at: Utc::now().timestamp_millis(),
        };

        self.repo.insert_user(&user).await?;

        Ok(UserResponse::from(user))
    }

    pub async fn get_or_create_by_address(&self, address: &str) -> Result<UserResponse, AppError> {
        let clean_address = address.trim().to_lowercase();
        if let Some(existing) = self.repo.find_by_address(&clean_address).await? {
            return Ok(UserResponse::from(existing));
        }

        let short_addr = if clean_address.len() >= 8 {
            &clean_address[2..8]
        } else {
            &clean_address
        };
        let default_username = format!("trader_{}", short_addr);

        let user = User {
            id: Uuid::new_v4().to_string(),
            address: Some(clean_address),
            username: default_username,
            created_at: Utc::now().timestamp_millis(),
        };

        self.repo.insert_user(&user).await?;
        Ok(UserResponse::from(user))
    }

    pub async fn get_user_by_id_or_address(&self, identifier: &str) -> Result<User, AppError> {
        let clean = identifier.trim();
        if clean.starts_with("0x") || clean.starts_with("0X") {
            if let Some(u) = self.repo.find_by_address(clean).await? {
                return Ok(u);
            }
        }

        if let Some(u) = self.repo.find_by_id(clean).await? {
            return Ok(u);
        }

        if let Some(u) = self.repo.find_by_username(clean).await? {
            return Ok(u);
        }

        Err(AppError::NotFound(format!(
            "User with identifier '{}' not found",
            clean
        )))
    }

    pub async fn get_user_by_id(&self, id: &str) -> Result<UserResponse, AppError> {
        let user = self
            .repo
            .find_by_id(id)
            .await?
            .ok_or_else(|| AppError::NotFound(format!("User with id '{}' not found", id)))?;

        Ok(UserResponse::from(user))
    }

    pub async fn get_user_by_address(&self, address: &str) -> Result<UserResponse, AppError> {
        let user = self
            .repo
            .find_by_address(address)
            .await?
            .ok_or_else(|| AppError::NotFound(format!("User with address '{}' not found", address)))?;

        Ok(UserResponse::from(user))
    }
}

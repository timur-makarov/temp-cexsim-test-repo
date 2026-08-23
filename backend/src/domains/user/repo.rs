use super::model::User;
use crate::error::AppError;
use crate::platform::database::DbPool;
use sqlx::Row;

#[derive(Clone)]
pub struct UserRepository {
    pool: DbPool,
}

impl UserRepository {
    pub fn new(pool: DbPool) -> Self {
        Self { pool }
    }

    pub async fn insert_user(&self, user: &User) -> Result<(), AppError> {
        let result = sqlx::query(
            r#"
            INSERT INTO users (id, address, username, created_at)
            VALUES (?, ?, ?, ?)
            "#,
        )
        .bind(&user.id)
        .bind(&user.address)
        .bind(&user.username)
        .bind(user.created_at)
        .execute(&self.pool)
        .await;

        match result {
            Ok(_) => Ok(()),
            Err(sqlx::Error::Database(db_err)) if db_err.is_unique_violation() => Err(
                AppError::Conflict("Username or address already exists".to_string()),
            ),
            Err(e) => Err(AppError::Database(e)),
        }
    }

    pub async fn find_by_id(&self, id: &str) -> Result<Option<User>, AppError> {
        let row = sqlx::query(
            r#"
            SELECT id, address, username, created_at
            FROM users
            WHERE id = ?
            "#,
        )
        .bind(id)
        .fetch_optional(&self.pool)
        .await?;

        Ok(row.map(|r| User {
            id: r.get("id"),
            address: r.get("address"),
            username: r.get("username"),
            created_at: r.get("created_at"),
        }))
    }

    pub async fn find_by_address(&self, address: &str) -> Result<Option<User>, AppError> {
        let row = sqlx::query(
            r#"
            SELECT id, address, username, created_at
            FROM users
            WHERE LOWER(address) = LOWER(?)
            "#,
        )
        .bind(address)
        .fetch_optional(&self.pool)
        .await?;

        Ok(row.map(|r| User {
            id: r.get("id"),
            address: r.get("address"),
            username: r.get("username"),
            created_at: r.get("created_at"),
        }))
    }

    pub async fn find_by_username(&self, username: &str) -> Result<Option<User>, AppError> {
        let row = sqlx::query(
            r#"
            SELECT id, address, username, created_at
            FROM users
            WHERE LOWER(username) = LOWER(?)
            "#,
        )
        .bind(username)
        .fetch_optional(&self.pool)
        .await?;

        Ok(row.map(|r| User {
            id: r.get("id"),
            address: r.get("address"),
            username: r.get("username"),
            created_at: r.get("created_at"),
        }))
    }
}

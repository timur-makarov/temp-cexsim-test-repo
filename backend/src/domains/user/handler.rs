use super::dto::{CreateUserRequest, UserResponse};
use super::model::Actor;
use super::service::UserService;
use crate::error::{AppError, ErrorResponse};
use axum::{
    extract::{FromRef, FromRequestParts, Path, State},
    http::{header, request::Parts, HeaderName, StatusCode},
    routing::{get, post},
    Json, Router,
};
use std::sync::Arc;

pub static X_BOT_ID: HeaderName = HeaderName::from_static("x-bot-id");

#[derive(Debug, Clone)]
pub struct AuthUser(pub Actor);

impl<S> FromRequestParts<S> for AuthUser
where
    Arc<UserService>: FromRef<S>,
    S: Send + Sync,
{
    type Rejection = AppError;

    async fn from_request_parts(parts: &mut Parts, state: &S) -> Result<Self, Self::Rejection> {
        // 1. Check direct X-Bot-Id header
        if let Some(bot_val) = parts.headers.get(&X_BOT_ID).and_then(|v| v.to_str().ok()) {
            let bot_id = bot_val.trim();
            if !bot_id.is_empty() {
                return Ok(AuthUser(Actor {
                    id: if bot_id.starts_with("bot:") {
                        bot_id.to_string()
                    } else {
                        format!("bot:{}", bot_id)
                    },
                    username: bot_id.to_string(),
                    is_bot: true,
                }));
            }
        }

        // 2. Check Authorization header
        let auth_header = parts
            .headers
            .get(header::AUTHORIZATION)
            .and_then(|val| val.to_str().ok())
            .ok_or_else(|| AppError::Unauthorized("Missing Authorization header".to_string()))?;

        let token = auth_header
            .strip_prefix("Bearer ")
            .or_else(|| auth_header.strip_prefix("bearer "))
            .ok_or_else(|| {
                AppError::Unauthorized(
                    "Invalid Authorization header format. Expected 'Bearer <token>'".to_string(),
                )
            })?
            .trim();

        if token.is_empty() {
            return Err(AppError::Unauthorized(
                "Empty Authorization token".to_string(),
            ));
        }

        // Check if token is a bot identifier
        if token.starts_with("bot:") || token.starts_with("bot_") {
            return Ok(AuthUser(Actor {
                id: token.to_string(),
                username: token.to_string(),
                is_bot: true,
            }));
        }

        // Check if token is an Ethereum address
        if token.starts_with("0x") || token.starts_with("0X") {
            return Ok(AuthUser(Actor {
                id: token.to_lowercase(),
                username: token.to_string(),
                is_bot: false,
            }));
        }

        // Otherwise look up registered user by id or username
        let user_service = Arc::<UserService>::from_ref(state);
        let user = user_service
            .get_user_by_id_or_address(token)
            .await
            .map_err(|_| AppError::Unauthorized("Invalid user token or username".to_string()))?;

        Ok(AuthUser(Actor {
            id: user.id,
            username: user.username,
            is_bot: false,
        }))
    }
}

#[utoipa::path(
    post,
    path = "/api/v1/users",
    request_body = CreateUserRequest,
    responses(
        (status = 201, description = "User created successfully", body = UserResponse),
        (status = 400, description = "Invalid username", body = ErrorResponse),
        (status = 409, description = "Username already exists", body = ErrorResponse),
        (status = 500, description = "Internal server error", body = ErrorResponse)
    ),
    tag = "Users"
)]
pub async fn create_user(
    State(service): State<Arc<UserService>>,
    Json(payload): Json<CreateUserRequest>,
) -> Result<(StatusCode, Json<UserResponse>), AppError> {
    let response = service.create_user(payload).await?;
    Ok((StatusCode::CREATED, Json(response)))
}

#[utoipa::path(
    get,
    path = "/api/v1/users/me",
    responses(
        (status = 200, description = "Current authenticated user profile", body = UserResponse),
        (status = 401, description = "Unauthorized - invalid or missing API key", body = ErrorResponse),
        (status = 500, description = "Internal server error", body = ErrorResponse)
    ),
    security(
        ("BearerAuth" = [])
    ),
    tag = "Users"
)]
pub async fn get_me(
    auth: AuthUser,
    State(service): State<Arc<UserService>>,
) -> Result<Json<UserResponse>, AppError> {
    let user_resp = match service.get_user_by_id_or_address(&auth.0.id).await {
        Ok(user) => UserResponse::from(user),
        Err(_) => UserResponse {
            id: auth.0.id,
            address: None,
            username: auth.0.username,
            created_at: chrono::Utc::now().timestamp_millis(),
        },
    };
    Ok(Json(user_resp))
}

#[utoipa::path(
    get,
    path = "/api/v1/users/{address_or_id}",
    responses(
        (status = 200, description = "User profile by address or id", body = UserResponse),
        (status = 404, description = "User not found", body = ErrorResponse)
    ),
    tag = "Users"
)]
pub async fn get_user(
    State(service): State<Arc<UserService>>,
    Path(address_or_id): Path<String>,
) -> Result<Json<UserResponse>, AppError> {
    let user = service.get_user_by_id_or_address(&address_or_id).await?;
    Ok(Json(UserResponse::from(user)))
}

pub fn router<S>() -> Router<S>
where
    Arc<UserService>: FromRef<S>,
    S: Clone + Send + Sync + 'static,
{
    Router::new()
        .route("/users", post(create_user))
        .route("/users/me", get(get_me))
        .route("/users/{address_or_id}", get(get_user))
}

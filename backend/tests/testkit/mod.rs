pub mod anvil;
#[allow(unused_imports)]
pub use anvil::{spawn_test_server_with_anvil, AnvilTestServer, TEST_OPERATOR_API_KEY};

use axum::http::StatusCode;
use market::create_app;
#[allow(unused_imports)]
use market::domains::market::dto::{
    CandlePoint, HealthResponse, OrderBookDepthResponse, TradeHistoryResponse,
};
use market::domains::order::dto::{
    CancelAllOrdersResponse, CancelOrderResponse, ClosePositionResponse, OrderResponse,
    PlaceOrderRequest, PlaceOrderResponse, PositionHistoryResponse, PositionResponse,
};
use market::domains::order::model::{OrderSide, OrderType};
use market::domains::user::dto::{CreateUserRequest, UserResponse};
use market::platform::database::create_pool;
use reqwest::Client;
use std::net::SocketAddr;
use uuid::Uuid;

pub struct TestApp {
    pub base_url: String,
    pub client: Client,
    pub default_user: UserResponse,
    _db_path: String,
}

#[allow(dead_code)]
impl TestApp {
    pub async fn spawn() -> Self {
        let db_name = format!("test_market_{}.db", Uuid::new_v4());
        let db_url = format!("sqlite://{}?mode=rwc", db_name);

        let pool = create_pool(&db_url)
            .await
            .expect("Failed to create SQLite test pool");

        let app = create_app(pool);

        let listener = tokio::net::TcpListener::bind("127.0.0.1:0")
            .await
            .expect("Failed to bind ephemeral listener");

        let addr: SocketAddr = listener.local_addr().expect("Failed to get local addr");
        let base_url = format!("http://{}", addr);

        tokio::spawn(async move {
            axum::serve(listener, app).await.unwrap();
        });

        let client = Client::builder().build().unwrap();

        // Create default user for seamless testing
        let create_user_req = CreateUserRequest {
            username: format!("default_user_{}", &Uuid::new_v4().simple().to_string()[..8]),
            address: None,
        };

        let user_resp = client
            .post(format!("{}/api/v1/users", base_url))
            .json(&create_user_req)
            .send()
            .await
            .expect("Failed to create default user")
            .json::<UserResponse>()
            .await
            .expect("Failed to parse default user response");

        Self {
            base_url,
            client,
            default_user: user_resp,
            _db_path: db_name,
        }
    }

    pub async fn create_user(&self, username: &str) -> (StatusCode, reqwest::Response) {
        let req = CreateUserRequest {
            username: username.to_string(),
            address: None,
        };

        let resp = self
            .client
            .post(format!("{}/api/v1/users", self.base_url))
            .json(&req)
            .send()
            .await
            .expect("Failed to execute create user");

        (resp.status(), resp)
    }

    pub async fn create_user_success(&self, username: &str) -> UserResponse {
        let (status, resp) = self.create_user(username).await;
        assert_eq!(status, StatusCode::CREATED);
        resp.json().await.expect("Failed to parse UserResponse")
    }

    pub async fn get_me(&self, api_key: Option<&str>) -> (StatusCode, reqwest::Response) {
        let mut builder = self
            .client
            .get(format!("{}/api/v1/users/me", self.base_url));
        if let Some(key) = api_key {
            builder = builder.header("Authorization", format!("Bearer {}", key));
        }

        let resp = builder.send().await.expect("Failed to execute get me");
        (resp.status(), resp)
    }

    pub async fn place_order_raw(&self, payload: &serde_json::Value) -> reqwest::Response {
        self.client
            .post(format!("{}/api/v1/orders", self.base_url))
            .header(
                "Authorization",
                format!("Bearer {}", self.default_user.id),
            )
            .json(payload)
            .send()
            .await
            .expect("Failed to execute request")
    }

    pub async fn place_limit_order(
        &self,
        symbol: &str,
        side: OrderSide,
        price: i64,
        quantity: i64,
    ) -> (StatusCode, PlaceOrderResponse) {
        self.place_limit_order_as(&self.default_user.id, symbol, side, price, quantity)
            .await
    }

    pub async fn place_limit_order_as(
        &self,
        api_key: &str,
        symbol: &str,
        side: OrderSide,
        price: i64,
        quantity: i64,
    ) -> (StatusCode, PlaceOrderResponse) {
        let req = PlaceOrderRequest {
            symbol: symbol.to_string(),
            side,
            order_type: OrderType::Limit,
            price,
            quantity,
        };

        let resp = self
            .client
            .post(format!("{}/api/v1/orders", self.base_url))
            .header("Authorization", format!("Bearer {}", api_key))
            .json(&req)
            .send()
            .await
            .expect("Failed to execute place order");

        let status = resp.status();
        let body: PlaceOrderResponse = resp
            .json()
            .await
            .expect("Failed to parse PlaceOrderResponse");
        (status, body)
    }

    pub async fn place_market_order_as(
        &self,
        api_key: &str,
        symbol: &str,
        side: OrderSide,
        quantity: i64,
    ) -> (StatusCode, PlaceOrderResponse) {
        let req = PlaceOrderRequest {
            symbol: symbol.to_string(),
            side,
            order_type: OrderType::Market,
            price: 0,
            quantity,
        };

        let resp = self
            .client
            .post(format!("{}/api/v1/orders", self.base_url))
            .header("Authorization", format!("Bearer {}", api_key))
            .json(&req)
            .send()
            .await
            .expect("Failed to execute place market order");

        let status = resp.status();
        let body: PlaceOrderResponse = resp
            .json()
            .await
            .expect("Failed to parse PlaceOrderResponse");
        (status, body)
    }

    pub async fn list_orders_as(&self, api_key: &str, status: Option<&str>) -> Vec<OrderResponse> {
        let mut url = format!("{}/api/v1/orders", self.base_url);
        if let Some(st) = status {
            url.push_str(&format!("?status={}", st));
        }

        let resp = self
            .client
            .get(url)
            .header("Authorization", format!("Bearer {}", api_key))
            .send()
            .await
            .expect("Failed to execute list orders");

        assert_eq!(resp.status(), StatusCode::OK);
        resp.json()
            .await
            .expect("Failed to parse OrderResponse vec")
    }

    pub async fn list_user_trades_as(
        &self,
        api_key: &str,
    ) -> Vec<market::domains::order::dto::TradeResponse> {
        let resp = self
            .client
            .get(format!("{}/api/v1/users/me/trades", self.base_url))
            .header("Authorization", format!("Bearer {}", api_key))
            .send()
            .await
            .expect("Failed to execute list user trades");

        assert_eq!(resp.status(), StatusCode::OK);
        resp.json()
            .await
            .expect("Failed to parse TradeResponse vec")
    }

    pub async fn get_order(&self, id: &str) -> (StatusCode, reqwest::Response) {
        self.get_order_as(&self.default_user.id, id).await
    }

    pub async fn get_order_as(&self, api_key: &str, id: &str) -> (StatusCode, reqwest::Response) {
        let resp = self
            .client
            .get(format!("{}/api/v1/orders/{}", self.base_url, id))
            .header("Authorization", format!("Bearer {}", api_key))
            .send()
            .await
            .expect("Failed to execute get order");

        (resp.status(), resp)
    }

    pub async fn get_order_success(&self, id: &str) -> OrderResponse {
        let (status, resp) = self.get_order(id).await;
        assert_eq!(status, StatusCode::OK);
        resp.json().await.expect("Failed to parse OrderResponse")
    }

    pub async fn cancel_order(&self, id: &str) -> (StatusCode, reqwest::Response) {
        self.cancel_order_as(&self.default_user.id, id).await
    }

    pub async fn cancel_order_as(
        &self,
        api_key: &str,
        id: &str,
    ) -> (StatusCode, reqwest::Response) {
        let resp = self
            .client
            .delete(format!("{}/api/v1/orders/{}", self.base_url, id))
            .header("Authorization", format!("Bearer {}", api_key))
            .send()
            .await
            .expect("Failed to execute cancel order");

        (resp.status(), resp)
    }

    pub async fn cancel_order_success(&self, id: &str) -> CancelOrderResponse {
        let (status, resp) = self.cancel_order(id).await;
        assert_eq!(status, StatusCode::OK);
        resp.json()
            .await
            .expect("Failed to parse CancelOrderResponse")
    }

    pub async fn cancel_all_orders_as(
        &self,
        api_key: &str,
        symbol: Option<&str>,
    ) -> (StatusCode, CancelAllOrdersResponse) {
        let mut url = format!("{}/api/v1/orders", self.base_url);
        if let Some(s) = symbol {
            url.push_str(&format!("?symbol={}", s));
        }

        let resp = self
            .client
            .delete(url)
            .header("Authorization", format!("Bearer {}", api_key))
            .send()
            .await
            .expect("Failed to execute cancel all orders");

        let status = resp.status();
        let body: CancelAllOrdersResponse = resp
            .json()
            .await
            .expect("Failed to parse CancelAllOrdersResponse");
        (status, body)
    }

    pub async fn close_position_as(
        &self,
        api_key: &str,
        symbol: &str,
    ) -> (StatusCode, reqwest::Response) {
        let resp = self
            .client
            .post(format!(
                "{}/api/v1/positions/{}/close",
                self.base_url, symbol
            ))
            .header("Authorization", format!("Bearer {}", api_key))
            .send()
            .await
            .expect("Failed to execute close position");

        (resp.status(), resp)
    }

    pub async fn close_position_success(
        &self,
        api_key: &str,
        symbol: &str,
    ) -> ClosePositionResponse {
        let (status, resp) = self.close_position_as(api_key, symbol).await;
        assert_eq!(status, StatusCode::OK);
        resp.json()
            .await
            .expect("Failed to parse ClosePositionResponse")
    }

    pub async fn get_positions_as(&self, api_key: &str) -> Vec<PositionResponse> {
        let resp = self
            .client
            .get(format!("{}/api/v1/users/me/positions", self.base_url))
            .header("Authorization", format!("Bearer {}", api_key))
            .send()
            .await
            .expect("Failed to execute get positions");

        assert_eq!(resp.status(), StatusCode::OK);
        resp.json()
            .await
            .expect("Failed to parse Vec<PositionResponse>")
    }

    pub async fn get_position_history_as(
        &self,
        api_key: &str,
        symbol: Option<&str>,
    ) -> Vec<PositionHistoryResponse> {
        let mut url = format!("{}/api/v1/users/me/position-history", self.base_url);
        if let Some(s) = symbol {
            url.push_str(&format!("?symbol={}", s));
        }

        let resp = self
            .client
            .get(url)
            .header("Authorization", format!("Bearer {}", api_key))
            .send()
            .await
            .expect("Failed to execute get position history");

        assert_eq!(resp.status(), StatusCode::OK);
        resp.json()
            .await
            .expect("Failed to parse Vec<PositionHistoryResponse>")
    }

    pub async fn connect_user_ws(
        &self,
        api_key: &str,
    ) -> tokio_tungstenite::WebSocketStream<tokio_tungstenite::MaybeTlsStream<tokio::net::TcpStream>>
    {
        let ws_url = format!(
            "{}/api/v1/ws/user/{}",
            self.base_url.replace("http", "ws"),
            api_key
        );
        let (ws_stream, _) = tokio_tungstenite::connect_async(ws_url)
            .await
            .expect("Failed to connect to User WebSocket");
        ws_stream
    }

    pub async fn connect_user_ws_query(
        &self,
        api_key: &str,
    ) -> tokio_tungstenite::WebSocketStream<tokio_tungstenite::MaybeTlsStream<tokio::net::TcpStream>>
    {
        let ws_url = format!(
            "{}/api/v1/ws/user?api_key={}",
            self.base_url.replace("http", "ws"),
            api_key
        );
        let (ws_stream, _) = tokio_tungstenite::connect_async(ws_url)
            .await
            .expect("Failed to connect to User WebSocket via query param");
        ws_stream
    }

    pub async fn get_orderbook(&self, symbol: &str) -> (StatusCode, OrderBookDepthResponse) {
        let resp = self
            .client
            .get(format!("{}/api/v1/orderbook/{}", self.base_url, symbol))
            .send()
            .await
            .expect("Failed to execute get orderbook");

        let status = resp.status();
        let body: OrderBookDepthResponse = resp
            .json()
            .await
            .expect("Failed to parse OrderBookDepthResponse");
        (status, body)
    }

    pub async fn get_trades(&self, symbol: &str) -> (StatusCode, TradeHistoryResponse) {
        let resp = self
            .client
            .get(format!("{}/api/v1/trades/{}", self.base_url, symbol))
            .send()
            .await
            .expect("Failed to execute get trades");

        let status = resp.status();
        let body: TradeHistoryResponse = resp
            .json()
            .await
            .expect("Failed to parse TradeHistoryResponse");
        (status, body)
    }

    pub async fn get_chart(
        &self,
        symbol: &str,
        start_ts: i64,
        end_ts: i64,
        interval: Option<&str>,
    ) -> (StatusCode, reqwest::Response) {
        let mut url = format!(
            "{}/api/v1/chart/{}?start_ts={}&end_ts={}",
            self.base_url, symbol, start_ts, end_ts
        );
        if let Some(i) = interval {
            url.push_str(&format!("&interval={}", i));
        }

        let resp = self
            .client
            .get(url)
            .send()
            .await
            .expect("Failed to execute get chart");

        (resp.status(), resp)
    }

    pub async fn get_health(&self) -> (StatusCode, HealthResponse) {
        let resp = self
            .client
            .get(format!("{}/api/v1/health", self.base_url))
            .send()
            .await
            .expect("Failed to execute get health");

        let status = resp.status();
        let body: HealthResponse = resp.json().await.expect("Failed to parse HealthResponse");
        (status, body)
    }

    pub async fn get_swagger_ui(&self) -> StatusCode {
        let resp = self
            .client
            .get(format!("{}/swagger-ui/", self.base_url))
            .send()
            .await
            .expect("Failed to fetch swagger-ui");

        resp.status()
    }
}

impl Drop for TestApp {
    fn drop(&mut self) {
        let _ = std::fs::remove_file(&self._db_path);
        let _ = std::fs::remove_file(format!("{}-wal", self._db_path));
        let _ = std::fs::remove_file(format!("{}-shm", self._db_path));
    }
}

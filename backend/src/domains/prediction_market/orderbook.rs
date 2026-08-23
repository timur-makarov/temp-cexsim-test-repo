use super::dto::{OrderBookLevel, PredictionOrderBookDepth};
use super::model::{OrderSide, OrderStatus, SignedOrder};
use parking_lot::RwLock;
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, HashMap, VecDeque};
use uuid::Uuid;

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct MatchResult {
    pub buy_order: SignedOrder,
    pub sell_order: SignedOrder,
    pub match_price_bps: i64,
    pub match_quantity: i64,
    pub collateral_amount: i64,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct MintMatchResult {
    pub buy_yes_order: SignedOrder,
    pub buy_no_order: SignedOrder,
    pub yes_price_bps: i64,
    pub no_price_bps: i64,
    pub match_quantity: i64,
    pub condition_id: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub enum OrderMatch {
    Direct(MatchResult),
    Mint(MintMatchResult),
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct LinkedOutcome {
    pub complementary_token_id: String,
    pub condition_id: String,
    pub is_yes: bool,
}

#[derive(Debug, Default)]
pub struct OutcomeOrderBook {
    pub token_id: String,
    // Price -> Queue of orders. Bids: high to low; Asks: low to high.
    pub bids: BTreeMap<i64, VecDeque<SignedOrder>>,
    pub asks: BTreeMap<i64, VecDeque<SignedOrder>>,
    pub order_map: HashMap<Uuid, (OrderSide, i64)>,
}

impl OutcomeOrderBook {
    pub fn new(token_id: String) -> Self {
        Self {
            token_id,
            bids: BTreeMap::new(),
            asks: BTreeMap::new(),
            order_map: HashMap::new(),
        }
    }

    pub fn cancel_order(&mut self, order_id: &Uuid) -> Option<SignedOrder> {
        if let Some((side, price)) = self.order_map.remove(order_id) {
            match side {
                OrderSide::Buy => {
                    if let Some(queue) = self.bids.get_mut(&price) {
                        if let Some(pos) = queue.iter().position(|o| o.id == *order_id) {
                            let mut cancelled = queue.remove(pos)?;
                            cancelled.status = OrderStatus::Cancelled;
                            if queue.is_empty() {
                                self.bids.remove(&price);
                            }
                            return Some(cancelled);
                        }
                    }
                }
                OrderSide::Sell => {
                    if let Some(queue) = self.asks.get_mut(&price) {
                        if let Some(pos) = queue.iter().position(|o| o.id == *order_id) {
                            let mut cancelled = queue.remove(pos)?;
                            cancelled.status = OrderStatus::Cancelled;
                            if queue.is_empty() {
                                self.asks.remove(&price);
                            }
                            return Some(cancelled);
                        }
                    }
                }
            }
        }
        None
    }

    pub fn flush(&mut self) {
        self.bids.clear();
        self.asks.clear();
        self.order_map.clear();
    }

    pub fn get_depth(&self) -> PredictionOrderBookDepth {
        let mut bids = Vec::new();
        for (&price, queue) in self.bids.iter().rev() {
            let total_qty: i64 = queue.iter().map(|o| o.quantity - o.filled_quantity).sum();
            if total_qty > 0 {
                bids.push(OrderBookLevel {
                    price_bps: price,
                    quantity: total_qty,
                    total: (total_qty * price) / 100,
                });
            }
        }

        let mut asks = Vec::new();
        for (&price, queue) in self.asks.iter() {
            let total_qty: i64 = queue.iter().map(|o| o.quantity - o.filled_quantity).sum();
            if total_qty > 0 {
                asks.push(OrderBookLevel {
                    price_bps: price,
                    quantity: total_qty,
                    total: (total_qty * price) / 100,
                });
            }
        }

        let best_bid = bids.first().map(|b| b.price_bps);
        let best_ask = asks.first().map(|a| a.price_bps);
        let mid_price_bps = match (best_bid, best_ask) {
            (Some(b), Some(a)) => Some((b + a) / 2),
            (Some(b), None) => Some(b),
            (None, Some(a)) => Some(a),
            (None, None) => None,
        };

        PredictionOrderBookDepth {
            token_id: self.token_id.clone(),
            bids,
            asks,
            mid_price_bps,
        }
    }
}

pub struct PredictionOrderBookEngine {
    books: RwLock<HashMap<String, OutcomeOrderBook>>,
    linked_tokens: RwLock<HashMap<String, LinkedOutcome>>,
}

impl Default for PredictionOrderBookEngine {
    fn default() -> Self {
        Self::new()
    }
}

impl PredictionOrderBookEngine {
    pub fn new() -> Self {
        Self {
            books: RwLock::new(HashMap::new()),
            linked_tokens: RwLock::new(HashMap::new()),
        }
    }

    pub fn link_market(&self, yes_token_id: &str, no_token_id: &str, condition_id: &str) {
        let mut links = self.linked_tokens.write();
        links.insert(
            yes_token_id.to_string(),
            LinkedOutcome {
                complementary_token_id: no_token_id.to_string(),
                condition_id: condition_id.to_string(),
                is_yes: true,
            },
        );
        links.insert(
            no_token_id.to_string(),
            LinkedOutcome {
                complementary_token_id: yes_token_id.to_string(),
                condition_id: condition_id.to_string(),
                is_yes: false,
            },
        );
    }

    pub fn get_linked_outcome(&self, token_id: &str) -> Option<LinkedOutcome> {
        let links = self.linked_tokens.read();
        links.get(token_id).cloned()
    }

    pub fn place_order(&self, mut order: SignedOrder) -> (Vec<OrderMatch>, Option<SignedOrder>) {
        let mut matches = Vec::new();
        let remaining_qty = order.quantity - order.filled_quantity;
        if remaining_qty <= 0 {
            return (matches, None);
        }

        let link_opt = self.get_linked_outcome(&order.token_id);
        let mut books = self.books.write();

        match order.side {
            OrderSide::Sell => {
                // Match against resting bids on the same token (highest bid first)
                let book = books
                    .entry(order.token_id.clone())
                    .or_insert_with(|| OutcomeOrderBook::new(order.token_id.clone()));

                let mut current_unfilled = remaining_qty;
                let mut bid_prices: Vec<i64> = book.bids.keys().cloned().collect();
                bid_prices.sort_by(|a, b| b.cmp(a)); // Highest bid first

                for bid_price in bid_prices {
                    if bid_price < order.price_bps || current_unfilled <= 0 {
                        break;
                    }

                    if let Some(queue) = book.bids.get_mut(&bid_price) {
                        while let Some(mut resting_bid) = queue.pop_front() {
                            let resting_unfilled =
                                resting_bid.quantity - resting_bid.filled_quantity;
                            let match_qty = std::cmp::min(current_unfilled, resting_unfilled);

                            current_unfilled -= match_qty;
                            order.filled_quantity += match_qty;
                            resting_bid.filled_quantity += match_qty;

                            let collateral = (match_qty * bid_price) / 100;

                            if resting_bid.filled_quantity < resting_bid.quantity {
                                resting_bid.status = OrderStatus::PartiallyFilled;
                            } else {
                                resting_bid.status = OrderStatus::Filled;
                                book.order_map.remove(&resting_bid.id);
                            }

                            matches.push(OrderMatch::Direct(MatchResult {
                                buy_order: resting_bid.clone(),
                                sell_order: order.clone(),
                                match_price_bps: bid_price,
                                match_quantity: match_qty,
                                collateral_amount: collateral,
                            }));

                            if resting_bid.status == OrderStatus::PartiallyFilled {
                                queue.push_front(resting_bid);
                                break;
                            }

                            if current_unfilled <= 0 {
                                break;
                            }
                        }
                    }
                }

                book.bids.retain(|_, q| !q.is_empty());

                if order.filled_quantity < order.quantity {
                    order.status = if order.filled_quantity > 0 {
                        OrderStatus::PartiallyFilled
                    } else {
                        OrderStatus::Open
                    };
                    book.order_map
                        .insert(order.id, (OrderSide::Sell, order.price_bps));
                    book.asks
                        .entry(order.price_bps)
                        .or_default()
                        .push_back(order.clone());
                    (matches, Some(order))
                } else {
                    order.status = OrderStatus::Filled;
                    (matches, None)
                }
            }
            OrderSide::Buy => {
                // BUY order matching:
                // Can match with:
                // 1. Direct resting asks on the same token (effective ask price = P_ask, where P_ask <= order.price_bps)
                // 2. Complementary resting bids on the opposite token (implied ask price = 100 - P_comp_bid <= order.price_bps)
                // Priority: lowest effective ask price first; if tied, FIFO by created_at.

                // Ensure incoming book exists
                books
                    .entry(order.token_id.clone())
                    .or_insert_with(|| OutcomeOrderBook::new(order.token_id.clone()));

                let mut current_unfilled = remaining_qty;

                while current_unfilled > 0 {
                    // Candidate 1: Best direct ask on same token
                    let direct_cand: Option<(i64, SignedOrder)> = books
                        .get(&order.token_id)
                        .and_then(|b| {
                            for (&price, queue) in b.asks.iter() {
                                if let Some(front_order) = queue.front() {
                                    return Some((price, front_order.clone()));
                                }
                            }
                            None
                        });

                    // Candidate 2: Best complementary bid on opposite token
                    let comp_cand: Option<(i64, SignedOrder)> = if let Some(ref link) = link_opt {
                        books.get(&link.complementary_token_id).and_then(|b| {
                            for (&price, queue) in b.bids.iter().rev() {
                                if let Some(front_order) = queue.front() {
                                    return Some((price, front_order.clone()));
                                }
                            }
                            None
                        })
                    } else {
                        None
                    };

                    let direct_eff_price = direct_cand.as_ref().map(|(p, _)| *p);
                    let comp_eff_price = comp_cand.as_ref().map(|(p, _)| 100 - *p);

                    let direct_valid = direct_eff_price
                        .map(|p| p <= order.price_bps)
                        .unwrap_or(false);
                    let comp_valid = comp_eff_price
                        .map(|p| p <= order.price_bps)
                        .unwrap_or(false);

                    if !direct_valid && !comp_valid {
                        // No more matching orders available
                        break;
                    }

                    // Choose whether to match direct or mint
                    let choose_direct = match (direct_valid, comp_valid) {
                        (true, false) => true,
                        (false, true) => false,
                        (true, true) => {
                            let p_direct = direct_eff_price.unwrap();
                            let p_comp = comp_eff_price.unwrap();
                            if p_direct < p_comp {
                                true
                            } else if p_comp < p_direct {
                                false
                            } else {
                                // Equal price: compare timestamps (FIFO)
                                let t_direct = direct_cand.as_ref().unwrap().1.created_at;
                                let t_comp = comp_cand.as_ref().unwrap().1.created_at;
                                t_direct <= t_comp
                            }
                        }
                        (false, false) => unreachable!(),
                    };

                    if choose_direct {
                        // Match against direct resting ask
                        let (ask_price, _) = direct_cand.unwrap();
                        let book = books.get_mut(&order.token_id).unwrap();

                        if let Some(queue) = book.asks.get_mut(&ask_price) {
                            if let Some(mut resting_ask) = queue.pop_front() {
                                let resting_unfilled =
                                    resting_ask.quantity - resting_ask.filled_quantity;
                                let match_qty = std::cmp::min(current_unfilled, resting_unfilled);

                                current_unfilled -= match_qty;
                                order.filled_quantity += match_qty;
                                resting_ask.filled_quantity += match_qty;

                                if resting_ask.filled_quantity < resting_ask.quantity {
                                    resting_ask.status = OrderStatus::PartiallyFilled;
                                    queue.push_front(resting_ask.clone());
                                } else {
                                    resting_ask.status = OrderStatus::Filled;
                                    book.order_map.remove(&resting_ask.id);
                                }

                                if queue.is_empty() {
                                    book.asks.remove(&ask_price);
                                }

                                let collateral = (match_qty * ask_price) / 100;
                                matches.push(OrderMatch::Direct(MatchResult {
                                    buy_order: order.clone(),
                                    sell_order: resting_ask,
                                    match_price_bps: ask_price,
                                    match_quantity: match_qty,
                                    collateral_amount: collateral,
                                }));
                            }
                        }
                    } else {
                        // Match against complementary resting bid (Mint match)
                        let link = link_opt.as_ref().unwrap();
                        let (comp_bid_price, _) = comp_cand.unwrap();
                        let comp_book = books.get_mut(&link.complementary_token_id).unwrap();

                        if let Some(queue) = comp_book.bids.get_mut(&comp_bid_price) {
                            if let Some(mut resting_bid) = queue.pop_front() {
                                let resting_unfilled =
                                    resting_bid.quantity - resting_bid.filled_quantity;
                                let match_qty = std::cmp::min(current_unfilled, resting_unfilled);

                                current_unfilled -= match_qty;
                                order.filled_quantity += match_qty;
                                resting_bid.filled_quantity += match_qty;

                                if resting_bid.filled_quantity < resting_bid.quantity {
                                    resting_bid.status = OrderStatus::PartiallyFilled;
                                    queue.push_front(resting_bid.clone());
                                } else {
                                    resting_bid.status = OrderStatus::Filled;
                                    comp_book.order_map.remove(&resting_bid.id);
                                }

                                if queue.is_empty() {
                                    comp_book.bids.remove(&comp_bid_price);
                                }

                                // Maker (resting bid) gets exact bid price; incoming taker gets 100 - comp_bid_price
                                let comp_exec_price = comp_bid_price;
                                let in_exec_price = 100 - comp_bid_price;

                                let (buy_yes_order, buy_no_order, yes_price_bps, no_price_bps) =
                                    if link.is_yes {
                                        // Incoming order is YES buyer, resting order is NO buyer
                                        (order.clone(), resting_bid, in_exec_price, comp_exec_price)
                                    } else {
                                        // Incoming order is NO buyer, resting order is YES buyer
                                        (resting_bid, order.clone(), comp_exec_price, in_exec_price)
                                    };

                                matches.push(OrderMatch::Mint(MintMatchResult {
                                    buy_yes_order,
                                    buy_no_order,
                                    yes_price_bps,
                                    no_price_bps,
                                    match_quantity: match_qty,
                                    condition_id: link.condition_id.clone(),
                                }));
                            }
                        }
                    }
                }

                let book = books.get_mut(&order.token_id).unwrap();
                if order.filled_quantity < order.quantity {
                    order.status = if order.filled_quantity > 0 {
                        OrderStatus::PartiallyFilled
                    } else {
                        OrderStatus::Open
                    };
                    book.order_map
                        .insert(order.id, (OrderSide::Buy, order.price_bps));
                    book.bids
                        .entry(order.price_bps)
                        .or_default()
                        .push_back(order.clone());
                    (matches, Some(order))
                } else {
                    order.status = OrderStatus::Filled;
                    (matches, None)
                }
            }
        }
    }

    pub fn cancel_order(&self, token_id: &str, order_id: &Uuid) -> Option<SignedOrder> {
        let mut books = self.books.write();
        if let Some(book) = books.get_mut(token_id) {
            book.cancel_order(order_id)
        } else {
            None
        }
    }

    pub fn flush_token(&self, token_id: &str) {
        let mut books = self.books.write();
        if let Some(book) = books.get_mut(token_id) {
            book.flush();
        }
    }

    pub fn flush_tokens(&self, token_ids: &[&str]) {
        let mut books = self.books.write();
        for &tid in token_ids {
            if let Some(book) = books.get_mut(tid) {
                book.flush();
            }
        }
    }

    pub fn get_depth(&self, token_id: &str) -> PredictionOrderBookDepth {
        let books = self.books.read();
        if let Some(book) = books.get(token_id) {
            book.get_depth()
        } else {
            PredictionOrderBookDepth {
                token_id: token_id.to_string(),
                bids: Vec::new(),
                asks: Vec::new(),
                mid_price_bps: None,
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use chrono::Utc;

    fn make_test_order(
        token_id: &str,
        side: OrderSide,
        price_bps: i64,
        quantity: i64,
        maker: &str,
    ) -> SignedOrder {
        SignedOrder {
            id: Uuid::new_v4(),
            market_id: Uuid::new_v4(),
            token_id: token_id.to_string(),
            maker: maker.to_string(),
            taker: "0x0".to_string(),
            maker_amount: "1000".to_string(),
            taker_amount: "1000".to_string(),
            side,
            price_bps,
            quantity,
            filled_quantity: 0,
            fee_rate_bps: 0,
            nonce: 1,
            expiration: 9999999999,
            signature: "0xMockSignatureValid".to_string(),
            status: OrderStatus::Open,
            created_at: Utc::now(),
        }
    }

    #[test]
    fn test_cross_outcome_mint_on_match_basic() {
        let engine = PredictionOrderBookEngine::new();
        let yes_token = "0xYES_1";
        let no_token = "0xNO_1";
        let condition = "0xCOND_1";

        engine.link_market(yes_token, no_token, condition);

        // 1. User 1 places resting BUY YES @ 60¢ (100 shares)
        let buy_yes = make_test_order(yes_token, OrderSide::Buy, 60, 100, "0xUser1");
        let (matches1, remaining1) = engine.place_order(buy_yes);
        assert!(matches1.is_empty());
        assert!(remaining1.is_some());
        assert_eq!(remaining1.unwrap().status, OrderStatus::Open);

        // Check depth on YES
        let depth_yes = engine.get_depth(yes_token);
        assert_eq!(depth_yes.bids.len(), 1);
        assert_eq!(depth_yes.bids[0].price_bps, 60);
        assert_eq!(depth_yes.bids[0].quantity, 100);

        // 2. User 2 places crossing BUY NO @ 45¢ (100 shares) (60 + 45 = 105 >= 100)
        let buy_no = make_test_order(no_token, OrderSide::Buy, 45, 100, "0xUser2");
        let (matches2, remaining2) = engine.place_order(buy_no);

        assert_eq!(matches2.len(), 1);
        assert!(remaining2.is_none(), "User 2 order should be fully filled");

        match &matches2[0] {
            OrderMatch::Mint(mint) => {
                assert_eq!(mint.match_quantity, 100);
                assert_eq!(mint.buy_yes_order.maker, "0xUser1");
                assert_eq!(mint.buy_no_order.maker, "0xUser2");
                assert_eq!(mint.yes_price_bps, 60); // resting maker price respected
                assert_eq!(mint.no_price_bps, 40); // 100 - 60 = 40 (User 2 gets 5¢ price improvement!)
                assert_eq!(mint.condition_id, condition);
            }
            _ => panic!("Expected Mint match"),
        }

        // Depth on both YES and NO should now be empty
        let depth_yes_after = engine.get_depth(yes_token);
        let depth_no_after = engine.get_depth(no_token);
        assert!(depth_yes_after.bids.is_empty());
        assert!(depth_no_after.bids.is_empty());
    }

    #[test]
    fn test_cross_outcome_mint_on_match_reverse_order() {
        let engine = PredictionOrderBookEngine::new();
        let yes_token = "0xYES_2";
        let no_token = "0xNO_2";
        let condition = "0xCOND_2";

        engine.link_market(yes_token, no_token, condition);

        // 1. User 2 places resting BUY NO @ 35¢ (50 shares)
        let buy_no = make_test_order(no_token, OrderSide::Buy, 35, 50, "0xUser2");
        let (matches1, remaining1) = engine.place_order(buy_no);
        assert!(matches1.is_empty());
        assert!(remaining1.is_some());

        // 2. User 1 places crossing BUY YES @ 70¢ (50 shares) (35 + 70 = 105 >= 100)
        let buy_yes = make_test_order(yes_token, OrderSide::Buy, 70, 50, "0xUser1");
        let (matches2, remaining2) = engine.place_order(buy_yes);

        assert_eq!(matches2.len(), 1);
        assert!(remaining2.is_none());

        match &matches2[0] {
            OrderMatch::Mint(mint) => {
                assert_eq!(mint.match_quantity, 50);
                assert_eq!(mint.buy_yes_order.maker, "0xUser1");
                assert_eq!(mint.buy_no_order.maker, "0xUser2");
                assert_eq!(mint.no_price_bps, 35); // resting maker price
                assert_eq!(mint.yes_price_bps, 65); // 100 - 35 = 65 (User 1 gets 5¢ price improvement!)
            }
            _ => panic!("Expected Mint match"),
        }
    }

    #[test]
    fn test_interleaved_direct_and_mint_match_price_priority() {
        let engine = PredictionOrderBookEngine::new();
        let yes_token = "0xYES_3";
        let no_token = "0xNO_3";
        let condition = "0xCOND_3";

        engine.link_market(yes_token, no_token, condition);

        // Direct ask on YES @ 65¢ (30 shares)
        let sell_yes = make_test_order(yes_token, OrderSide::Sell, 65, 30, "0xSellerDirect");
        engine.place_order(sell_yes);

        // Resting bid on NO @ 40¢ (30 shares) -> Implied Ask on YES is 60¢!
        let buy_no = make_test_order(no_token, OrderSide::Buy, 40, 30, "0xBuyerComp");
        engine.place_order(buy_no);

        // Incoming BUY YES @ 70¢ (50 shares)
        let incoming_buy = make_test_order(yes_token, OrderSide::Buy, 70, 50, "0xIncomingBuyer");
        let (matches, remaining) = engine.place_order(incoming_buy);

        assert_eq!(matches.len(), 2);
        assert!(remaining.is_none());

        // First match should be the Mint match @ 60¢ (30 shares) because 60¢ < 65¢
        match &matches[0] {
            OrderMatch::Mint(mint) => {
                assert_eq!(mint.match_quantity, 30);
                assert_eq!(mint.yes_price_bps, 60);
                assert_eq!(mint.no_price_bps, 40);
                assert_eq!(mint.buy_yes_order.maker, "0xIncomingBuyer");
                assert_eq!(mint.buy_no_order.maker, "0xBuyerComp");
            }
            _ => panic!("Expected first match to be Mint match"),
        }

        // Second match should be the Direct ask match @ 65¢ (remaining 20 shares)
        match &matches[1] {
            OrderMatch::Direct(direct) => {
                assert_eq!(direct.match_quantity, 20);
                assert_eq!(direct.match_price_bps, 65);
                assert_eq!(direct.buy_order.maker, "0xIncomingBuyer");
                assert_eq!(direct.sell_order.maker, "0xSellerDirect");
            }
            _ => panic!("Expected second match to be Direct match"),
        }

        // Remaining 10 shares on direct ask should still be in YES asks
        let depth = engine.get_depth(yes_token);
        assert_eq!(depth.asks.len(), 1);
        assert_eq!(depth.asks[0].price_bps, 65);
        assert_eq!(depth.asks[0].quantity, 10);
    }
}

export interface CandlePoint {
  time: number;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
}

export interface UserResponse {
  id: string;
  username: string;
  address: string;
  api_key?: string;
  created_at: number;
}

export interface TradeResponse {
  id: string;
  symbol: string;
  buy_order_id: string;
  sell_order_id: string;
  buyer_user_id: string;
  seller_user_id: string;
  price: number;
  quantity: number;
  taker_side: 'BUY' | 'SELL';
  created_at: number;
}

export interface PriceLevel {
  price: number;
  quantity: number;
  order_count: number;
}

export interface WsDepthPayload {
  mid_price: number;
  bids: PriceLevel[];
  asks: PriceLevel[];
}

export interface WsSnapshotPayload {
  type: string;
  symbol: string;
  timestamp: number;
  depth: WsDepthPayload;
  trades: TradeResponse[];
}

export interface OrderResponse {
  id: string;
  user_id: string;
  symbol: string;
  side: 'BUY' | 'SELL';
  order_type: 'LIMIT' | 'MARKET';
  price: number;
  quantity: number;
  filled_quantity: number;
  remaining_quantity: number;
  status: 'OPEN' | 'PARTIALLY_FILLED' | 'FILLED' | 'CANCELLED';
  created_at: number;
  updated_at: number;
}

export interface PlaceOrderRequest {
  symbol: string;
  side: 'BUY' | 'SELL';
  order_type: 'LIMIT' | 'MARKET';
  price: number;
  quantity: number;
}

export interface PlaceOrderResponse {
  order: OrderResponse;
  trades: TradeResponse[];
}

export interface CancelOrderResponse {
  order: OrderResponse;
  message: string;
}

export interface CancelAllOrdersResponse {
  cancelled_count: number;
  orders: OrderResponse[];
  message: string;
}

export interface ClosePositionResponse {
  symbol: string;
  closed_quantity: number;
  order: OrderResponse;
  trades: TradeResponse[];
  message: string;
}

export interface PositionResponse {
  id: string;
  symbol: string;
  side: 'LONG' | 'SHORT';
  quantity: number;
  entry_price: number;
  mark_price: number;
  unrealized_pnl: number;
  unrealized_pnl_pct: number;
  created_at: number;
  updated_at: number;
}

export interface PositionHistoryResponse {
  id: string;
  symbol: string;
  side: 'LONG' | 'SHORT';
  quantity: number;
  entry_price: number;
  exit_price: number;
  realized_pnl: number;
  created_at: number;
  closed_at: number;
}

export interface WsUserSnapshotPayload {
  type: string;
  timestamp: number;
  positions: PositionResponse[];
  position_history: PositionHistoryResponse[];
  open_orders: OrderResponse[];
  trades: TradeResponse[];
}


export interface PredictionMarketDTO {
  id: string;
  slug: string;
  title: string;
  category: string;
  description: string;
  oracle_address: string;
  question_id: string;
  condition_id: string;
  yes_token_id: string;
  no_token_id: string;
  end_date: string;
  status: 'OPEN' | 'RESOLVED' | 'PAUSED';
  resolved_outcome?: 'YES' | 'NO' | 'VOID';
  created_at: string;
}

export interface PredictionMarketCandidateDTO {
  id: string;
  name: string;
  question_id: string;
  condition_id: string;
  yes_token_id: string;
  no_token_id: string;
}

export interface PredictionMarketGroupDTO {
  id: string;
  market_id: string;
  title: string;
  category: string;
  description: string;
  status: 'OPEN' | 'RESOLVED' | 'PAUSED';
  resolved_candidate_id?: string;
  candidates: PredictionMarketCandidateDTO[];
  created_at: string;
}

export interface PredictionOrderBookLevelDTO {
  price_bps: number;
  quantity: number;
  order_count: number;
}

export interface PredictionOrderBookDepthDTO {
  token_id: string;
  bids: PredictionOrderBookLevelDTO[];
  asks: PredictionOrderBookLevelDTO[];
}

export interface SignedOrderDTO {
  id: string;
  market_id: string;
  token_id: string;
  maker: string;
  taker: string;
  maker_amount: string;
  taker_amount: string;
  side: 'BUY' | 'SELL';
  price_bps: number;
  quantity: number;
  filled_quantity: number;
  fee_rate_bps: number;
  nonce: number;
  expiration: number;
  signature: string;
  status: 'OPEN' | 'PARTIALLY_FILLED' | 'FILLED' | 'CANCELLED';
  created_at: string;
}

export interface EIP712OrderPayloadDTO {
  maker: string;
  taker: string;
  token_id: string;
  maker_amount: string;
  taker_amount: string;
  side: 'BUY' | 'SELL';
  fee_rate_bps: number;
  nonce: number;
  expiration: number;
  signature: string;
}

export interface PlacePredictionOrderRequest {
  market_id: string;
  price_bps: number;
  quantity: number;
  order: EIP712OrderPayloadDTO;
}

export interface FaucetResponseDTO {
  tx_hash: string;
  recipient: string;
  amount: number;
  message: string;
}

export interface CreateMarketGroupCandidateInput {
  name: string;
  question_id: string;
  condition_id: string;
  yes_token_id: string;
  no_token_id: string;
}

export interface CreateMarketGroupRequest {
  market_id: string;
  title: string;
  category: string;
  description: string;
  candidates: CreateMarketGroupCandidateInput[];
}

export interface ContractAddressesDTO {
  chainId: number;
  makarCoin: string;
  conditionalTokens: string;
  negRiskAdapter: string;
  testOracle: string;
  ctfExchange: string;
  entryPoint: string;
  accountFactory: string;
  paymaster: string;
}

const API_BASE = '/api/v1';

/** The message of a failed response's `ErrorResponse` body (`error`), or `fallback`. */
async function errorMessage(res: Response, fallback: string): Promise<string> {
  const body: unknown = await res.json().catch(() => null);
  if (body === null || typeof body !== 'object') return fallback;
  if ('error' in body && typeof body.error === 'string' && body.error !== '') return body.error;
  if ('message' in body && typeof body.message === 'string' && body.message !== '') return body.message;
  return fallback;
}

export const api = {
  async getContractAddresses(): Promise<ContractAddressesDTO> {
    const res = await fetch(`${API_BASE}/prediction-markets/addresses`);
    if (!res.ok) {
      throw new Error(`Failed to fetch contract addresses: ${res.statusText}`);
    }
    return res.json();
  },

  async getPredictionMarkets(): Promise<PredictionMarketDTO[]> {
    const res = await fetch(`${API_BASE}/prediction-markets`);
    if (!res.ok) {
      throw new Error(`Failed to fetch prediction markets: ${res.statusText}`);
    }
    return res.json();
  },

  async getPredictionMarket(id: string): Promise<PredictionMarketDTO> {
    const res = await fetch(`${API_BASE}/prediction-markets/${encodeURIComponent(id)}`);
    if (!res.ok) {
      throw new Error(`Failed to fetch prediction market ${id}: ${res.statusText}`);
    }
    return res.json();
  },

  async getPredictionMarketGroups(): Promise<PredictionMarketGroupDTO[]> {
    const res = await fetch(`${API_BASE}/prediction-markets/groups`);
    if (!res.ok) {
      throw new Error(`Failed to fetch prediction groups: ${res.statusText}`);
    }
    return res.json();
  },

  async createPredictionMarketGroup(req: CreateMarketGroupRequest): Promise<PredictionMarketGroupDTO> {
    const res = await fetch(`${API_BASE}/prediction-markets/groups`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(req),
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({ message: res.statusText }));
      throw new Error(err.message || 'Failed to create prediction market group');
    }
    return res.json();
  },

  async createPredictionMarket(payload: {
    title: string;
    category: string;
    description: string;
    oracle_address: string;
    question_id: string;
    condition_id: string;
    yes_token_id: string;
    no_token_id: string;
    end_date: string;
  }): Promise<PredictionMarketDTO> {
    const res = await fetch(`${API_BASE}/prediction-markets`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({ message: res.statusText }));
      throw new Error(err.message || 'Failed to create prediction market');
    }
    return res.json();
  },

  async getPredictionOrderbook(tokenId: string): Promise<PredictionOrderBookDepthDTO> {
    const res = await fetch(`${API_BASE}/prediction-markets/${encodeURIComponent(tokenId)}/orderbook`);
    if (!res.ok) {
      throw new Error(`Failed to fetch orderbook for ${tokenId}`);
    }
    return res.json();
  },

  async placePredictionOrder(req: PlacePredictionOrderRequest): Promise<SignedOrderDTO> {
    const res = await fetch(`${API_BASE}/prediction-markets/orders`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(req),
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({ message: res.statusText }));
      throw new Error(err.error || err.message || 'Failed to place prediction order');
    }
    return res.json();
  },

  async getUserPredictionOrders(makerAddress: string): Promise<SignedOrderDTO[]> {
    const res = await fetch(`${API_BASE}/prediction-markets/users/${encodeURIComponent(makerAddress)}/orders`);
    if (!res.ok) {
      throw new Error(`Failed to fetch user prediction orders`);
    }
    return res.json();
  },

  async getUserPredictionTrades(makerAddress: string): Promise<TradeResponse[]> {
    const res = await fetch(`${API_BASE}/prediction-markets/users/${encodeURIComponent(makerAddress)}/trades`);
    if (!res.ok) {
      throw new Error(`Failed to fetch user prediction trades`);
    }
    return res.json();
  },

  /**
   * Cancel a prediction order. `signature` is the EIP-712 `CancelOrder(string orderId,uint256 deadline)`
   * signature by the key that signed the order.
   */
  async cancelPredictionOrder(orderId: string, signature: string, deadline: number): Promise<void> {
    const res = await fetch(`${API_BASE}/prediction-markets/orders/${encodeURIComponent(orderId)}/cancel`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ signature, deadline }),
    });
    if (!res.ok) {
      throw new Error(await errorMessage(res, 'Failed to cancel prediction order'));
    }
  },

  /**
   * Request faucet MakarCoins. `signature` is the EIP-712
   * `FaucetRequest(address recipient,uint256 amount,uint256 deadline)` signature by the recipient's
   * key (or the owner key of the recipient smart account). One mint per recipient per minute.
   */
  async requestFaucet(
    recipient: string,
    amount: number,
    signature: string,
    deadline: number
  ): Promise<FaucetResponseDTO> {
    const res = await fetch(`${API_BASE}/prediction-markets/faucet`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ recipient, amount, signature, deadline }),
    });
    if (!res.ok) {
      throw new Error(await errorMessage(res, res.statusText || 'Failed to request faucet tokens'));
    }
    return res.json();
  },

  async getUserBalances(address: string): Promise<{
    address: string;
    collateral_balance: number;
    outcome_balances: Record<string, number>;
  }> {
    const res = await fetch(`${API_BASE}/prediction-markets/users/${encodeURIComponent(address)}/balances`);
    if (!res.ok) {
      throw new Error(`Failed to fetch balances for ${address}: ${res.statusText}`);
    }
    return res.json();
  },

  async resolvePredictionMarketGroup(groupId: string, winningCandidateId: string): Promise<void> {
    const res = await fetch(`${API_BASE}/prediction-markets/groups/${encodeURIComponent(groupId)}/resolve`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ winning_candidate_id: winningCandidateId }),
    });
    if (!res.ok) {
      throw new Error(`Failed to resolve prediction market group`);
    }
  },

  async redeemPredictionMarketPositions(
    conditionId: string,
    userAddress: string,
    indexSets: number[] = [1, 2]
  ): Promise<{ tx_hash: string; message: string }> {
    const res = await fetch(`${API_BASE}/prediction-markets/positions/redeem`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        condition_id: conditionId,
        user_address: userAddress,
        index_sets: indexSets,
      }),
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({ message: res.statusText }));
      throw new Error(err.message || 'Failed to redeem winning positions');
    }
    return res.json();
  },

  async deploySmartAccount(owner: string): Promise<{ account: string; tx_hash: string; message: string }> {
    const res = await fetch(`${API_BASE}/prediction-markets/account/deploy`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ owner }),
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({ message: res.statusText }));
      throw new Error(err.message || err.error || 'Failed to deploy smart account');
    }
    return res.json();
  },

  async resolvePredictionMarket(marketId: string, outcome: 'YES' | 'NO' | 'VOID'): Promise<void> {
    const res = await fetch(`${API_BASE}/prediction-markets/${encodeURIComponent(marketId)}/resolve`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ outcome }),
    });
    if (!res.ok) {
      throw new Error(`Failed to resolve prediction market`);
    }
  },

  async getChartData(
    symbol: string,
    startTs: number,
    endTs: number,
    interval: string = '1m'
  ): Promise<CandlePoint[]> {
    const res = await fetch(
      `${API_BASE}/chart/${encodeURIComponent(symbol)}?start_ts=${startTs}&end_ts=${endTs}&interval=${encodeURIComponent(interval)}`
    );
    if (!res.ok) {
      throw new Error(`Failed to fetch chart data: ${res.statusText}`);
    }
    return res.json();
  },

  async createUser(username: string): Promise<UserResponse> {
    const res = await fetch(`${API_BASE}/users`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username }),
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({ message: res.statusText }));
      throw new Error(err.message || 'Failed to create user');
    }
    return res.json();
  },

  async getMe(apiKey: string): Promise<UserResponse> {
    const res = await fetch(`${API_BASE}/users/me`, {
      headers: {
        Authorization: `Bearer ${apiKey}`,
      },
    });
    if (!res.ok) {
      throw new Error('Invalid API key');
    }
    return res.json();
  },

  async placeOrder(apiKey: string, req: PlaceOrderRequest): Promise<PlaceOrderResponse> {
    const res = await fetch(`${API_BASE}/orders`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        Authorization: `Bearer ${apiKey}`,
      },
      body: JSON.stringify(req),
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({ message: res.statusText }));
      throw new Error(err.message || 'Failed to place order');
    }
    return res.json();
  },

  async cancelOrder(apiKey: string, orderId: string): Promise<CancelOrderResponse> {
    const res = await fetch(`${API_BASE}/orders/${encodeURIComponent(orderId)}`, {
      method: 'DELETE',
      headers: {
        Authorization: `Bearer ${apiKey}`,
      },
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({ message: res.statusText }));
      throw new Error(err.message || 'Failed to cancel order');
    }
    return res.json();
  },

  async cancelAllOrders(apiKey: string, symbol?: string): Promise<CancelAllOrdersResponse> {
    const params = new URLSearchParams();
    if (symbol) params.append('symbol', symbol);
    const query = params.toString() ? `?${params.toString()}` : '';

    const res = await fetch(`${API_BASE}/orders${query}`, {
      method: 'DELETE',
      headers: {
        Authorization: `Bearer ${apiKey}`,
      },
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({ message: res.statusText }));
      throw new Error(err.message || 'Failed to cancel all orders');
    }
    return res.json();
  },

  async closePosition(apiKey: string, symbol: string): Promise<ClosePositionResponse> {
    const res = await fetch(`${API_BASE}/positions/${encodeURIComponent(symbol)}/close`, {
      method: 'POST',
      headers: {
        Authorization: `Bearer ${apiKey}`,
      },
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({ message: res.statusText }));
      throw new Error(err.message || 'Failed to close position');
    }
    return res.json();
  },

  async getPositions(apiKey: string): Promise<PositionResponse[]> {
    const res = await fetch(`${API_BASE}/users/me/positions`, {
      headers: {
        Authorization: `Bearer ${apiKey}`,
      },
    });
    if (!res.ok) {
      throw new Error('Failed to fetch positions');
    }
    return res.json();
  },

  async getOrders(apiKey: string, status?: string, symbol?: string): Promise<OrderResponse[]> {
    const params = new URLSearchParams();
    if (status) params.append('status', status);
    if (symbol) params.append('symbol', symbol);

    const query = params.toString() ? `?${params.toString()}` : '';
    const res = await fetch(`${API_BASE}/orders${query}`, {
      headers: {
        Authorization: `Bearer ${apiKey}`,
      },
    });
    if (!res.ok) {
      throw new Error('Failed to fetch user orders');
    }
    return res.json();
  },

  async getUserTrades(apiKey: string, symbol?: string): Promise<TradeResponse[]> {
    const params = new URLSearchParams();
    if (symbol) params.append('symbol', symbol);

    const query = params.toString() ? `?${params.toString()}` : '';
    const res = await fetch(`${API_BASE}/users/me/trades${query}`, {
      headers: {
        Authorization: `Bearer ${apiKey}`,
      },
    });
    if (!res.ok) {
      throw new Error('Failed to fetch user trades');
    }
    return res.json();
  },

  async getPositionHistory(apiKey: string, symbol?: string, limit?: number): Promise<PositionHistoryResponse[]> {
    const params = new URLSearchParams();
    if (symbol) params.append('symbol', symbol);
    if (limit) params.append('limit', limit.toString());

    const query = params.toString() ? `?${params.toString()}` : '';
    const res = await fetch(`${API_BASE}/users/me/position-history${query}`, {
      headers: {
        Authorization: `Bearer ${apiKey}`,
      },
    });
    if (!res.ok) {
      throw new Error('Failed to fetch position history');
    }
    return res.json();
  },
};




import {
  api,
  OrderResponse,
  PositionHistoryResponse,
  PositionResponse,
  TradeResponse,
  UserResponse,
  WsUserSnapshotPayload,
} from '../services/api';
import { formatCurrencyCents, formatPercent } from '../services/pnl';

export class PositionsDockComponent {
  private currentSymbol: string;
  private currentUser: UserResponse | null = null;
  private currentTab: 'positions' | 'history' | 'orders' | 'trades' = 'positions';
  private currentMarkPriceCents: number = 0;

  private userPositions: PositionResponse[] = [];
  private positionHistory: PositionHistoryResponse[] = [];
  private userOrders: OrderResponse[] = [];
  private userTrades: TradeResponse[] = [];
  private isRefreshing: boolean = false;

  constructor(initialSymbol: string) {
    this.currentSymbol = initialSymbol;
    this.init();
  }

  public setSymbol(symbol: string) {
    this.currentSymbol = symbol;
    this.render();
  }

  public setUser(user: UserResponse | null) {
    this.currentUser = user;
    if (user) {
      this.refreshData();
    } else {
      this.userPositions = [];
      this.positionHistory = [];
      this.userOrders = [];
      this.userTrades = [];
      this.render();
    }
  }

  public updateMarkPrice(midPriceCents: number) {
    if (this.currentMarkPriceCents !== midPriceCents) {
      this.currentMarkPriceCents = midPriceCents;
      // Update mark price and recalculate unrealized PnL on active positions
      for (const pos of this.userPositions) {
        if (pos.symbol.toUpperCase() === this.currentSymbol.toUpperCase()) {
          pos.mark_price = midPriceCents;
          if (pos.side === 'LONG') {
            pos.unrealized_pnl = pos.quantity * (midPriceCents - pos.entry_price);
            pos.unrealized_pnl_pct =
              pos.entry_price > 0 ? ((midPriceCents - pos.entry_price) / pos.entry_price) * 100 : 0;
          } else {
            pos.unrealized_pnl = pos.quantity * (pos.entry_price - midPriceCents);
            pos.unrealized_pnl_pct =
              pos.entry_price > 0 ? ((pos.entry_price - midPriceCents) / pos.entry_price) * 100 : 0;
          }
        }
      }
      if (this.currentTab === 'positions') {
        this.renderTabContentOnly();
      }
    }
  }

  public updateUserSnapshot(snapshot: WsUserSnapshotPayload) {
    this.userPositions = snapshot.positions || [];
    this.positionHistory = snapshot.position_history || [];
    this.userOrders = snapshot.open_orders || [];
    this.userTrades = snapshot.trades || [];
    this.render();
  }

  public async refreshData() {
    if (!this.currentUser || this.isRefreshing) return;
    this.isRefreshing = true;

    try {
      const authKey = this.currentUser.address;
      const [positions, history, orders, trades] = await Promise.all([
        api.getPositions(authKey),
        api.getPositionHistory(authKey),
        api.getOrders(authKey),
        api.getUserTrades(authKey),
      ]);

      this.userPositions = positions;
      this.positionHistory = history;
      this.userOrders = orders;
      this.userTrades = trades;
      this.render();
    } catch (err) {
      console.error('Failed to load user position data:', err);
    } finally {
      this.isRefreshing = false;
    }
  }

  private init() {
    this.render();
  }

  private render() {
    const container = document.getElementById('positions-dock-container');
    if (!container) return;

    const openOrdersCount = this.userOrders.filter(
      (o) => o.status === 'OPEN' || o.status === 'PARTIALLY_FILLED'
    ).length;
    const positionsCount = this.userPositions.length;
    const historyCount = this.positionHistory.length;
    const tradesCount = this.userTrades.length;

    container.innerHTML = `
      <div class="dock-panel">
        <div class="dock-header">
          <div class="dock-tabs">
            <button class="dock-tab ${this.currentTab === 'positions' ? 'active' : ''}" data-tab="positions">
              Positions ${positionsCount > 0 ? `<span class="dock-badge active-badge">${positionsCount}</span>` : ''}
            </button>
            <button class="dock-tab ${this.currentTab === 'history' ? 'active' : ''}" data-tab="history">
              Position History ${historyCount > 0 ? `<span class="dock-badge">${historyCount}</span>` : ''}
            </button>
            <button class="dock-tab ${this.currentTab === 'orders' ? 'active' : ''}" data-tab="orders">
              Open Orders <span class="dock-badge">${openOrdersCount}</span>
            </button>
            <button class="dock-tab ${this.currentTab === 'trades' ? 'active' : ''}" data-tab="trades">
              Trade History <span class="dock-badge">${tradesCount}</span>
            </button>
          </div>
          <div class="dock-actions">
            ${this.currentTab === 'orders' && openOrdersCount > 0 ? `
              <button id="cancel-all-orders-btn" class="btn btn-danger-sm" title="Cancel all active resting orders">
                ✕ Cancel All (${openOrdersCount})
              </button>
            ` : ''}
            <button id="refresh-dock-btn" class="btn btn-ghost-sm" title="Refresh Orders & Position">
              🔄 Sync
            </button>
          </div>
        </div>

        <div class="dock-body">
          ${!this.currentUser ? this.renderLoggedOutState() : this.renderTabContent()}
        </div>
      </div>
    `;

    this.attachEvents();
  }

  private renderTabContentOnly() {
    const body = document.querySelector('.dock-body');
    if (body) {
      body.innerHTML = !this.currentUser ? this.renderLoggedOutState() : this.renderTabContent();
      this.attachEvents();
    }
  }

  private renderLoggedOutState(): string {
    return `
      <div class="dock-empty-state">
        <div class="empty-icon">🔒</div>
        <div class="empty-title">Authentication Required</div>
        <div class="empty-desc">Login or generate an API key above to view your active positions, open orders, and live P&L.</div>
      </div>
    `;
  }

  private renderTabContent(): string {
    switch (this.currentTab) {
      case 'positions':
        return this.renderPositionsHtml();
      case 'history':
        return this.renderPositionHistoryHtml();
      case 'orders':
        return this.renderOrdersHtml();
      case 'trades':
        return this.renderTradesHtml();
    }
  }

  private renderPositionsHtml(): string {
    if (this.userPositions.length === 0) {
      return `
        <div class="dock-empty-state">
          <div class="empty-icon">📊</div>
          <div class="empty-title">No Active Position</div>
          <div class="empty-desc">Place an order to open a position. Fills will update active positions in real-time.</div>
        </div>
      `;
    }

    return `
      <div class="positions-table-wrapper">
        <table class="terminal-table">
          <thead>
            <tr>
              <th>Symbol</th>
              <th>Side</th>
              <th>Size</th>
              <th>Entry Price</th>
              <th>Mark Price</th>
              <th>Unrealized P&L ($)</th>
              <th>Unrealized P&L (%)</th>
              <th class="text-right">Action</th>
            </tr>
          </thead>
          <tbody>
            ${this.userPositions
        .map((pos) => {
          const isLong = pos.side === 'LONG';
          const isProfit = pos.unrealized_pnl >= 0;
          const pnlClass = isProfit ? 'text-green' : 'text-red';
          const sideBadgeClass = isLong ? 'badge-buy' : 'badge-sell';

          return `
                  <tr>
                    <td class="font-mono font-bold text-white">${pos.symbol}</td>
                    <td>
                      <span class="badge ${sideBadgeClass}">${pos.side}</span>
                    </td>
                    <td class="font-mono font-bold ${isLong ? 'text-green' : 'text-red'}">
                      ${isLong ? '+' : '-'}${pos.quantity}
                    </td>
                    <td class="font-mono">${formatCurrencyCents(pos.entry_price)}</td>
                    <td class="font-mono text-gold">${pos.mark_price > 0 ? formatCurrencyCents(pos.mark_price) : '--'}</td>
                    <td class="font-mono font-bold ${pnlClass}">
                      ${formatCurrencyCents(pos.unrealized_pnl)}
                    </td>
                    <td class="font-mono ${pnlClass}">
                      ${formatPercent(pos.unrealized_pnl_pct)}
                    </td>
                    <td class="text-right">
                      <button class="btn btn-close-pos" data-symbol="${pos.symbol}" title="Close position with Market order">
                        Close
                      </button>
                    </td>
                  </tr>
                `;
        })
        .join('')}
          </tbody>
        </table>
      </div>
    `;
  }

  private renderPositionHistoryHtml(): string {
    if (this.positionHistory.length === 0) {
      return `
        <div class="dock-empty-state">
          <div class="empty-icon">📜</div>
          <div class="empty-title">No Closed Position History</div>
          <div class="empty-desc">When you close a position, its end realized P&L record will be archived here.</div>
        </div>
      `;
    }

    return `
      <div class="positions-table-wrapper">
        <table class="terminal-table">
          <thead>
            <tr>
              <th>Closed Time</th>
              <th>Symbol</th>
              <th>Side</th>
              <th>Closed Size</th>
              <th>Entry Price</th>
              <th>Exit Price</th>
              <th>Realized P&L ($)</th>
            </tr>
          </thead>
          <tbody>
            ${this.positionHistory
        .map((h) => {
          const isLong = h.side === 'LONG';
          const isProfit = h.realized_pnl >= 0;
          const pnlClass = isProfit ? 'text-green' : 'text-red';
          const sideBadgeClass = isLong ? 'badge-buy' : 'badge-sell';
          const time = new Date(h.closed_at).toLocaleTimeString();

          return `
                  <tr>
                    <td class="font-mono text-muted">${time}</td>
                    <td class="font-mono font-bold text-white">${h.symbol}</td>
                    <td>
                      <span class="badge ${sideBadgeClass}">${h.side}</span>
                    </td>
                    <td class="font-mono">${h.quantity}</td>
                    <td class="font-mono">${formatCurrencyCents(h.entry_price)}</td>
                    <td class="font-mono">${formatCurrencyCents(h.exit_price)}</td>
                    <td class="font-mono font-bold ${pnlClass}">
                      ${formatCurrencyCents(h.realized_pnl)}
                    </td>
                  </tr>
                `;
        })
        .join('')}
          </tbody>
        </table>
      </div>
    `;
  }

  private renderOrdersHtml(): string {
    const openOrders = this.userOrders.filter(
      (o) => o.status === 'OPEN' || o.status === 'PARTIALLY_FILLED'
    );

    if (openOrders.length === 0) {
      return `
        <div class="dock-empty-state">
          <div class="empty-icon">📝</div>
          <div class="empty-title">No Open Resting Orders</div>
          <div class="empty-desc">You have no active resting limit orders on the book.</div>
        </div>
      `;
    }

    return `
      <div class="positions-table-wrapper">
        <table class="terminal-table">
          <thead>
            <tr>
              <th>Time</th>
              <th>Symbol</th>
              <th>Side</th>
              <th>Type</th>
              <th>Price</th>
              <th>Quantity</th>
              <th>Filled</th>
              <th>Status</th>
              <th class="text-right">Action</th>
            </tr>
          </thead>
          <tbody>
            ${openOrders
        .map((o) => {
          const isBuy = o.side === 'BUY';
          const time = new Date(o.created_at).toLocaleTimeString();
          const fillPct = Math.round((o.filled_quantity / o.quantity) * 100);

          return `
                  <tr>
                    <td class="font-mono text-muted">${time}</td>
                    <td class="font-mono font-bold">${o.symbol}</td>
                    <td>
                      <span class="badge ${isBuy ? 'badge-buy' : 'badge-sell'}">${o.side}</span>
                    </td>
                    <td class="font-mono text-muted">${o.order_type}</td>
                    <td class="font-mono">${formatCurrencyCents(o.price)}</td>
                    <td class="font-mono">${o.quantity}</td>
                    <td class="font-mono">
                      <span class="fill-bar-wrapper">
                        <span>${o.filled_quantity}/${o.quantity}</span>
                        <span class="fill-pct">(${fillPct}%)</span>
                      </span>
                    </td>
                    <td>
                      <span class="status-tag status-${o.status.toLowerCase()}">${o.status}</span>
                    </td>
                    <td class="text-right">
                      <button class="btn btn-cancel-order" data-order-id="${o.id}">Cancel</button>
                    </td>
                  </tr>
                `;
        })
        .join('')}
          </tbody>
        </table>
      </div>
    `;
  }

  private renderTradesHtml(): string {
    if (this.userTrades.length === 0) {
      return `
        <div class="dock-empty-state">
          <div class="empty-icon">📜</div>
          <div class="empty-title">No Trade History</div>
          <div class="empty-desc">Executed trade fills will be archived here.</div>
        </div>
      `;
    }

    return `
      <div class="positions-table-wrapper">
        <table class="terminal-table">
          <thead>
            <tr>
              <th>Time</th>
              <th>Symbol</th>
              <th>Side</th>
              <th>Price</th>
              <th>Quantity</th>
              <th>Total Value</th>
              <th>Role</th>
            </tr>
          </thead>
          <tbody>
            ${this.userTrades
        .map((t) => {
          const isBuyer = t.buyer_user_id === this.currentUser?.id;
          const isTaker = (isBuyer && t.taker_side === 'BUY') || (!isBuyer && t.taker_side === 'SELL');
          const time = new Date(t.created_at).toLocaleTimeString();
          const totalValue = t.price * t.quantity;

          return `
                  <tr>
                    <td class="font-mono text-muted">${time}</td>
                    <td class="font-mono font-bold">${t.symbol}</td>
                    <td>
                      <span class="badge ${isBuyer ? 'badge-buy' : 'badge-sell'}">${isBuyer ? 'BUY' : 'SELL'}</span>
                    </td>
                    <td class="font-mono font-bold ${isBuyer ? 'text-green' : 'text-red'}">
                      ${formatCurrencyCents(t.price)}
                    </td>
                    <td class="font-mono">${t.quantity}</td>
                    <td class="font-mono text-gold">${formatCurrencyCents(totalValue)}</td>
                    <td class="font-mono text-muted">${isTaker ? 'TAKER' : 'MAKER'}</td>
                  </tr>
                `;
        })
        .join('')}
          </tbody>
        </table>
      </div>
    `;
  }

  private attachEvents() {
    // Tab switching
    document.querySelectorAll('.dock-tab').forEach((tab) => {
      tab.addEventListener('click', () => {
        const tabName = tab.getAttribute('data-tab') as 'positions' | 'history' | 'orders' | 'trades';
        if (tabName && tabName !== this.currentTab) {
          this.currentTab = tabName;
          this.render();
        }
      });
    });

    // Refresh button
    document.getElementById('refresh-dock-btn')?.addEventListener('click', () => {
      this.refreshData();
    });

    // Cancel All orders button
    document.getElementById('cancel-all-orders-btn')?.addEventListener('click', async (e) => {
      if (!this.currentUser) return;
      const btn = e.currentTarget as HTMLButtonElement;
      btn.disabled = true;
      btn.textContent = '...';

      try {
        const authKey = this.currentUser.api_key || this.currentUser.address || this.currentUser.id;
        await api.cancelAllOrders(authKey);
        await this.refreshData();
      } catch (err: any) {
        alert(`Failed to cancel all orders: ${err.message}`);
        btn.disabled = false;
        btn.textContent = '✕ Cancel All';
      }
    });

    // Close position button
    document.querySelectorAll('.btn-close-pos').forEach((btn) => {
      btn.addEventListener('click', async (e) => {
        const button = e.currentTarget as HTMLButtonElement;
        const symbol = button.getAttribute('data-symbol');
        if (!symbol || !this.currentUser) return;

        button.disabled = true;
        button.textContent = '...';

        try {
          const authKey = this.currentUser.api_key || this.currentUser.address || this.currentUser.id;
          await api.closePosition(authKey, symbol);
          await this.refreshData();
        } catch (err: any) {
          alert(`Failed to close position: ${err.message}`);
          button.disabled = false;
          button.textContent = 'Close';
        }
      });
    });

    // Cancel order buttons
    document.querySelectorAll('.btn-cancel-order').forEach((btn) => {
      btn.addEventListener('click', async (e) => {
        const button = e.currentTarget as HTMLButtonElement;
        const orderId = button.getAttribute('data-order-id');
        if (!orderId || !this.currentUser) return;

        button.disabled = true;
        button.textContent = '...';

        try {
          const authKey = this.currentUser.api_key || this.currentUser.address || this.currentUser.id;
          await api.cancelOrder(authKey, orderId);
          await this.refreshData();
        } catch (err: any) {
          alert(`Failed to cancel order: ${err.message}`);
          button.disabled = false;
          button.textContent = 'Cancel';
        }
      });
    });
  }
}



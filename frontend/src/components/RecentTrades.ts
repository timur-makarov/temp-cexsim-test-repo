import { TradeResponse } from '../services/api';

export class RecentTradesComponent {
  private container: HTMLElement;

  constructor() {
    this.container = document.getElementById('trades-container')!;
  }

  public updateTrades(trades: TradeResponse[]) {
    if (!trades || trades.length === 0) {
      this.container.innerHTML = `<div class="empty-state">No executed trades</div>`;
      return;
    }

    this.container.innerHTML = trades
      .map((t) => {
        const timeFmt = this.formatTime(t.created_at);
        const priceFmt = (t.price / 100).toFixed(2);
        const isBuy = t.taker_side === 'BUY';
        const colorClass = isBuy ? 'text-green' : 'text-red';

        return `
          <div class="trade-row">
            <span class="trade-time">${timeFmt}</span>
            <span class="${colorClass}">${priceFmt}</span>
            <span class="text-right">${t.quantity}</span>
          </div>
        `;
      })
      .join('');
  }

  private formatTime(tsMillis: number): string {
    const d = new Date(tsMillis);
    const h = String(d.getHours()).padStart(2, '0');
    const m = String(d.getMinutes()).padStart(2, '0');
    const s = String(d.getSeconds()).padStart(2, '0');
    return `${h}:${m}:${s}`;
  }
}

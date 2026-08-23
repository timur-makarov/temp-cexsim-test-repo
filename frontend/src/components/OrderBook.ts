import { WsDepthPayload } from '../services/api';

export class OrderBookComponent {
  private asksContainer: HTMLElement;
  private bidsContainer: HTMLElement;
  private midPriceEl: HTMLElement;
  private spreadEl: HTMLElement;

  constructor() {
    this.asksContainer = document.getElementById('asks-container')!;
    this.bidsContainer = document.getElementById('bids-container')!;
    this.midPriceEl = document.getElementById('book-mid-price')!;
    this.spreadEl = document.getElementById('book-spread')!;
  }

  public updateDepth(depth: WsDepthPayload) {
    const { mid_price, bids, asks } = depth;

    // Update Mid Price and Spread
    const bestBid = bids.length > 0 ? bids[0].price : null;
    const bestAsk = asks.length > 0 ? asks[0].price : null;

    if (mid_price > 0) {
      this.midPriceEl.textContent = `$${(mid_price / 100).toFixed(2)}`;
    } else {
      this.midPriceEl.textContent = '--';
    }

    if (bestBid && bestAsk && bestAsk >= bestBid) {
      const spreadCents = bestAsk - bestBid;
      const spreadPct = ((spreadCents / mid_price) * 100).toFixed(3);
      this.spreadEl.textContent = `Spread: $${(spreadCents / 100).toFixed(2)} (${spreadPct}%)`;
    } else {
      this.spreadEl.textContent = 'Spread: --';
    }

    // Process Asks (show up to 10-12 levels, sorted DESC so lowest ask is at the bottom)
    const visibleAsks = asks.slice(0, 10).reverse(); // reverse for top-down display
    // Process Bids (show up to 10-12 levels, sorted DESC)
    const visibleBids = bids.slice(0, 10);

    // Calculate cumulative totals for depth visualization
    let runningAskTotal = 0;
    const askItems = visibleAsks.map((level) => {
      runningAskTotal += level.quantity;
      return { ...level, total: runningAskTotal };
    });

    let runningBidTotal = 0;
    const bidItems = visibleBids.map((level) => {
      runningBidTotal += level.quantity;
      return { ...level, total: runningBidTotal };
    });

    const maxVolume = Math.max(runningAskTotal, runningBidTotal, 1);

    // Render Asks
    if (askItems.length === 0) {
      this.asksContainer.innerHTML = `<div class="empty-state">No resting asks</div>`;
    } else {
      this.asksContainer.innerHTML = askItems
        .map((item) => {
          const depthPct = ((item.total / maxVolume) * 100).toFixed(1);
          const priceFmt = (item.price / 100).toFixed(2);
          return `
            <div class="orderbook-row">
              <div class="depth-bar depth-bar-ask" style="width: ${depthPct}%"></div>
              <span class="row-cell text-red">${priceFmt}</span>
              <span class="row-cell text-right">${item.quantity}</span>
              <span class="row-cell text-right text-muted">${item.total}</span>
            </div>
          `;
        })
        .join('');
    }

    // Render Bids
    if (bidItems.length === 0) {
      this.bidsContainer.innerHTML = `<div class="empty-state">No resting bids</div>`;
    } else {
      this.bidsContainer.innerHTML = bidItems
        .map((item) => {
          const depthPct = ((item.total / maxVolume) * 100).toFixed(1);
          const priceFmt = (item.price / 100).toFixed(2);
          return `
            <div class="orderbook-row">
              <div class="depth-bar depth-bar-bid" style="width: ${depthPct}%"></div>
              <span class="row-cell text-green">${priceFmt}</span>
              <span class="row-cell text-right">${item.quantity}</span>
              <span class="row-cell text-right text-muted">${item.total}</span>
            </div>
          `;
        })
        .join('');
    }
  }
}

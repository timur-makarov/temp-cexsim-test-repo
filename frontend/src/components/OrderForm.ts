import { api, PlaceOrderRequest, UserResponse } from '../services/api';

export class OrderFormComponent {
  private currentSymbol: string;
  private currentUser: UserResponse | null = null;
  private currentSide: 'BUY' | 'SELL' = 'BUY';
  private currentType: 'LIMIT' | 'MARKET' = 'LIMIT';
  private bestBidCents: number = 0;
  private bestAskCents: number = 0;
  private midPriceCents: number = 0;
  private onOrderPlaced: () => void;

  constructor(initialSymbol: string, onOrderPlaced: () => void) {
    this.currentSymbol = initialSymbol;
    this.onOrderPlaced = onOrderPlaced;
    this.init();
  }

  public setSymbol(symbol: string) {
    this.currentSymbol = symbol;
    this.updateLabels();
  }

  public setUser(user: UserResponse | null) {
    this.currentUser = user;
    this.updateDisabledState();
  }

  public updateMarketPrices(midPrice: number, bestBid?: number, bestAsk?: number) {
    this.midPriceCents = midPrice;
    if (bestBid) this.bestBidCents = bestBid;
    if (bestAsk) this.bestAskCents = bestAsk;

    const priceInput = document.getElementById('order-price-input') as HTMLInputElement;
    if (priceInput && (!priceInput.value || priceInput.value === '0') && this.currentType === 'LIMIT') {
      const defaultPrice = this.currentSide === 'BUY'
        ? (this.bestBidCents || this.midPriceCents)
        : (this.bestAskCents || this.midPriceCents);
      if (defaultPrice > 0) {
        priceInput.value = (defaultPrice / 100).toFixed(2);
        this.updateTotal();
      }
    }
  }

  private init() {
    this.render();
    this.attachEvents();
    this.updateDisabledState();
  }

  private render() {
    const container = document.getElementById('order-form-container');
    if (!container) return;

    container.innerHTML = `
      <div class="panel order-form-panel">
        <div class="panel-header">
          <div class="panel-title">
            <span>Place Order</span>
            <span id="order-form-pair" class="panel-subtitle">${this.currentSymbol}</span>
          </div>
        </div>

        <div class="order-form-content">
          <!-- Buy / Sell Selector -->
          <div class="order-side-tabs">
            <button id="side-buy-btn" class="side-tab active-buy">Buy</button>
            <button id="side-sell-btn" class="side-tab">Sell</button>
          </div>

          <!-- Limit / Market Selector -->
          <div class="order-type-tabs">
            <button id="type-limit-btn" class="type-tab active">Limit</button>
            <button id="type-market-btn" class="type-tab">Market</button>
          </div>

          <form id="order-placement-form" class="order-form">
            <!-- Price Input Group -->
            <div id="price-group" class="form-group">
              <div class="input-header">
                <label for="order-price-input">Price (USD)</label>
                <span id="best-price-hint" class="input-hint">Best: $0.00</span>
              </div>
              <div class="input-with-addons">
                <span class="input-prefix">$</span>
                <input
                  type="number"
                  id="order-price-input"
                  step="0.01"
                  min="0.01"
                  placeholder="0.00"
                  required
                />
              </div>
            </div>

            <!-- Quantity Input Group -->
            <div class="form-group">
              <div class="input-header">
                <label for="order-qty-input">Quantity</label>
                <span class="input-hint">Units</span>
              </div>
              <div class="input-with-addons">
                <input
                  type="number"
                  id="order-qty-input"
                  step="1"
                  min="1"
                  value="1"
                  required
                />
                <span class="input-suffix">BTC</span>
              </div>
            </div>

            <!-- Quick Qty Chips -->
            <div class="qty-shortcuts">
              <button type="button" class="qty-chip" data-qty="1">1</button>
              <button type="button" class="qty-chip" data-qty="5">5</button>
              <button type="button" class="qty-chip" data-qty="10">10</button>
              <button type="button" class="qty-chip" data-qty="25">25</button>
              <button type="button" class="qty-chip" data-qty="50">50</button>
            </div>

            <!-- Order Value Summary -->
            <div class="order-summary-box">
              <div class="summary-row">
                <span>Est. Order Value</span>
                <span id="order-est-total" class="summary-value">$0.00</span>
              </div>
            </div>

            <!-- Action Button -->
            <button type="submit" id="submit-order-btn" class="btn btn-buy-action btn-disabled" disabled>
              Login Required to Trade
            </button>

            <div id="order-status-msg" class="order-feedback hidden"></div>
          </form>
        </div>
      </div>
    `;
  }

  private attachEvents() {
    const buyBtn = document.getElementById('side-buy-btn')!;
    const sellBtn = document.getElementById('side-sell-btn')!;
    const limitBtn = document.getElementById('type-limit-btn')!;
    const marketBtn = document.getElementById('type-market-btn')!;
    const priceInput = document.getElementById('order-price-input') as HTMLInputElement;
    const qtyInput = document.getElementById('order-qty-input') as HTMLInputElement;
    const form = document.getElementById('order-placement-form') as HTMLFormElement;

    // Side switching
    buyBtn?.addEventListener('click', () => {
      this.currentSide = 'BUY';
      buyBtn.className = 'side-tab active-buy';
      sellBtn.className = 'side-tab';
      this.updateLabels();
    });

    sellBtn?.addEventListener('click', () => {
      this.currentSide = 'SELL';
      sellBtn.className = 'side-tab active-sell';
      buyBtn.className = 'side-tab';
      this.updateLabels();
    });

    // Type switching
    limitBtn?.addEventListener('click', () => {
      this.currentType = 'LIMIT';
      limitBtn.classList.add('active');
      marketBtn.classList.remove('active');
      document.getElementById('price-group')?.classList.remove('hidden');
      priceInput.required = true;
      this.updateTotal();
    });

    marketBtn?.addEventListener('click', () => {
      this.currentType = 'MARKET';
      marketBtn.classList.add('active');
      limitBtn.classList.remove('active');
      document.getElementById('price-group')?.classList.add('hidden');
      priceInput.required = false;
      this.updateTotal();
    });

    // Inputs value change
    priceInput?.addEventListener('input', () => this.updateTotal());
    qtyInput?.addEventListener('input', () => this.updateTotal());

    // Qty chip clicks
    document.querySelectorAll('.qty-chip').forEach((chip) => {
      chip.addEventListener('click', () => {
        const qty = chip.getAttribute('data-qty');
        if (qty && qtyInput) {
          qtyInput.value = qty;
          this.updateTotal();
        }
      });
    });

    // Form submission
    form?.addEventListener('submit', async (e) => {
      e.preventDefault();
      if (!this.currentUser) {
        this.showFeedback('Please login / set API key first', 'error');
        return;
      }
      await this.handleSubmit();
    });
  }

  private updateTotal() {
    const priceInput = document.getElementById('order-price-input') as HTMLInputElement;
    const qtyInput = document.getElementById('order-qty-input') as HTMLInputElement;
    const totalEl = document.getElementById('order-est-total');
    if (!totalEl) return;

    const qty = parseInt(qtyInput?.value || '0', 10);
    let price = parseFloat(priceInput?.value || '0');

    if (this.currentType === 'MARKET') {
      price = (this.currentSide === 'BUY' ? (this.bestAskCents || this.midPriceCents) : (this.bestBidCents || this.midPriceCents)) / 100;
    }

    if (qty > 0 && price > 0) {
      const total = qty * price;
      totalEl.textContent = `$${total.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
    } else {
      totalEl.textContent = '$0.00';
    }
  }

  private updateLabels() {
    const pairEl = document.getElementById('order-form-pair');
    const submitBtn = document.getElementById('submit-order-btn') as HTMLButtonElement | null;
    const hintEl = document.getElementById('best-price-hint');

    if (pairEl) pairEl.textContent = this.currentSymbol;

    if (submitBtn) {
      const asset = this.currentSymbol.split('-')[0] || 'BTC';
      const sideClass = this.currentSide === 'BUY' ? 'btn-buy-action' : 'btn-sell-action';

      if (!this.currentUser) {
        submitBtn.className = `btn ${sideClass} btn-disabled`;
        submitBtn.disabled = true;
        submitBtn.textContent = 'Login Required to Trade';
      } else {
        submitBtn.className = `btn ${sideClass}`;
        submitBtn.disabled = false;
        submitBtn.textContent = this.currentSide === 'BUY' ? `Buy ${asset}` : `Sell ${asset}`;
      }
    }

    if (hintEl) {
      const bestPrice = this.currentSide === 'BUY' ? this.bestAskCents : this.bestBidCents;
      hintEl.textContent = bestPrice > 0 ? `Best: $${(bestPrice / 100).toFixed(2)}` : 'Best: --';
    }

    this.updateTotal();
  }

  private updateDisabledState() {
    this.updateLabels();
  }

  private async handleSubmit() {
    if (!this.currentUser) {
      this.showFeedback('Please login / set API key first', 'error');
      return;
    }

    const priceInput = document.getElementById('order-price-input') as HTMLInputElement;
    const qtyInput = document.getElementById('order-qty-input') as HTMLInputElement;
    const submitBtn = document.getElementById('submit-order-btn') as HTMLButtonElement;

    const qty = parseInt(qtyInput.value, 10);
    if (!qty || qty <= 0) {
      this.showFeedback('Invalid quantity', 'error');
      return;
    }

    let priceCents = 0;
    if (this.currentType === 'LIMIT') {
      const priceDollars = parseFloat(priceInput.value);
      if (!priceDollars || priceDollars <= 0) {
        this.showFeedback('Invalid limit price', 'error');
        return;
      }
      priceCents = Math.round(priceDollars * 100);
    }

    const payload: PlaceOrderRequest = {
      symbol: this.currentSymbol,
      side: this.currentSide,
      order_type: this.currentType,
      price: priceCents,
      quantity: qty,
    };

    submitBtn.disabled = true;
    submitBtn.textContent = 'Submitting...';

    try {
      const authKey = this.currentUser.api_key || this.currentUser.address || this.currentUser.id;
      const res = await api.placeOrder(authKey, payload);
      const tradesCount = res.trades ? res.trades.length : 0;
      const status = res.order.status;

      let msg = `Order ${res.order.id.slice(0, 8)}: ${status}`;
      if (tradesCount > 0) {
        msg += ` (${tradesCount} fill${tradesCount > 1 ? 's' : ''})`;
      }
      this.showFeedback(msg, 'success');
      this.onOrderPlaced();
    } catch (err: any) {
      this.showFeedback(err.message || 'Failed to place order', 'error');
    } finally {
      this.updateDisabledState();
    }
  }

  private showFeedback(msg: string, type: 'success' | 'error') {
    const feedback = document.getElementById('order-status-msg');
    if (!feedback) return;
    feedback.className = `order-feedback ${type}`;
    feedback.textContent = msg;
    setTimeout(() => {
      feedback.className = 'order-feedback hidden';
    }, 4000);
  }
}

// Prediction Markets Component (Polymarket-style on Polygon Amoy & Local Launchpad)

import { AccountAbstractionService, updateAddresses, addresses } from '../services/accountAbstraction';
import { Web3AuthService } from '../services/web3AuthService';
import { PredictionMarketContractService } from '../services/predictionMarketContractService';
import {
  api,
  PredictionMarketDTO,
  PredictionMarketGroupDTO,
  PredictionOrderBookDepthDTO,
  SignedOrderDTO,
  UserResponse,
} from '../services/api';

export interface PredictionCandidate {
  id: string;
  name: string;
  probability: number;
  conditionId: string;
  yesTokenId: string;
  noTokenId: string;
}

export interface PredictionQuestion {
  id: string;
  title: string;
  category: string;
  description: string;
  endDate: string;
  volumeMkr: number;
  isGroup: boolean;
  candidates?: PredictionCandidate[];
  yesProbability: number; // 0 - 100
  noProbability: number;
  resolved: boolean;
  resolutionOutcome?: 'YES' | 'NO' | 'VOID' | string;
  conditionId: string;
  questionId: string;
  yesTokenId: string;
  noTokenId: string;
}

export class PredictionMarketsComponent {
  private container: HTMLElement;
  private questions: PredictionQuestion[] = [];
  private activeQuestion: PredictionQuestion | null = null;
  private selectedOutcome: 'YES' | 'NO' = 'YES';
  private currentTradeSide: 'BUY' | 'SELL' = 'BUY';
  private selectedCandidateIndex: number = 0;
  private userMkrBalance: number = 0;
  private userYesShares: number = 0;
  private userNoShares: number = 0;
  private userOpenOrders: SignedOrderDTO[] = [];
  private connectedAddressDisplay: string = 'Login to trade';
  private smartAccountFullAddress: `0x${string}` = '0x0000000000000000000000000000000000000000';
  private currentUser: UserResponse | null = null;
  private orderbookDepth: PredictionOrderBookDepthDTO | null = null;

  private createModalMode: 'BINARY' | 'GROUP' = 'BINARY';
  private createModalCandidates: string[] = ['Candidate 1', 'Candidate 2', 'Candidate 3'];
  private isCreatingMarket: boolean = false;

  private unsubscribeBalance: (() => void) | null = null;
  private orderbookPollTimer: any = null;

  constructor(container: HTMLElement, initialUser?: UserResponse | null) {
    this.container = container;
    this.currentUser = initialUser || null;
    this.init();
  }

  public async setUser(user: UserResponse | null) {
    this.currentUser = user;
    await this.initSmartAccount();
    this.render();
  }

  private async init() {
    try {
      const dynamicAddrs = await api.getContractAddresses();
      if (dynamicAddrs) {
        updateAddresses(dynamicAddrs);
      }
    } catch (e) {
      console.warn('Dynamic addresses fetch note:', e);
    }
    await this.fetchMarketsFromBackend();
    await this.initSmartAccount();
    this.startOrderbookPolling();
    this.render();
  }

  private async fetchMarketsFromBackend() {
    try {
      const [singleMarkets, groupMarkets] = await Promise.all([
        api.getPredictionMarkets().catch(() => [] as PredictionMarketDTO[]),
        api.getPredictionMarketGroups().catch(() => [] as PredictionMarketGroupDTO[]),
      ]);

      const list: PredictionQuestion[] = [];

      // Fetch live orderbooks for both YES and NO tokens of single markets in parallel
      const singleOrderbooks = await Promise.all(
        singleMarkets.flatMap((m) => [
          api.getPredictionOrderbook(m.yes_token_id).catch(() => null),
          api.getPredictionOrderbook(m.no_token_id).catch(() => null),
        ])
      );

      singleMarkets.forEach((m, idx) => {
        const yesBook = singleOrderbooks[idx * 2];
        const noBook = singleOrderbooks[idx * 2 + 1];
        let yesProb = 50;
        let vol = 0;

        const yesBid = yesBook && yesBook.bids.length > 0 ? yesBook.bids[0].price_bps : null;
        const yesAsk = yesBook && yesBook.asks.length > 0 ? yesBook.asks[0].price_bps : null;
        const noBid = noBook && noBook.bids.length > 0 ? noBook.bids[0].price_bps : null;
        const noAsk = noBook && noBook.asks.length > 0 ? noBook.asks[0].price_bps : null;

        if (yesBid !== null && yesAsk !== null) {
          yesProb = Math.round((yesBid + yesAsk) / 2);
        } else if (yesBid !== null) {
          yesProb = yesBid;
        } else if (yesAsk !== null) {
          yesProb = yesAsk;
        } else if (noBid !== null && noAsk !== null) {
          yesProb = 100 - Math.round((noBid + noAsk) / 2);
        } else if (noBid !== null) {
          yesProb = 100 - noBid;
        } else if (noAsk !== null) {
          yesProb = 100 - noAsk;
        }

        if (yesBook) {
          const totalBidVol = yesBook.bids.reduce((acc, b) => acc + (b.price_bps * b.quantity) / 100, 0);
          const totalAskVol = yesBook.asks.reduce((acc, a) => acc + (a.price_bps * a.quantity) / 100, 0);
          vol += totalBidVol + totalAskVol;
        }
        if (noBook) {
          const totalBidVol = noBook.bids.reduce((acc, b) => acc + (b.price_bps * b.quantity) / 100, 0);
          const totalAskVol = noBook.asks.reduce((acc, a) => acc + (a.price_bps * a.quantity) / 100, 0);
          vol += totalBidVol + totalAskVol;
        }

        list.push({
          id: m.id,
          title: m.title,
          category: m.category,
          description: m.description,
          endDate: new Date(m.end_date).toLocaleDateString(undefined, {
            month: 'short',
            day: 'numeric',
            year: 'numeric',
          }),
          volumeMkr: Math.round(vol),
          isGroup: false,
          yesProbability: yesProb,
          noProbability: 100 - yesProb,
          resolved: m.status === 'RESOLVED',
          resolutionOutcome: m.resolved_outcome,
          conditionId: m.condition_id,
          questionId: m.question_id,
          yesTokenId: m.yes_token_id,
          noTokenId: m.no_token_id,
        });
      });

      // Fetch candidate orderbooks for group markets in parallel
      for (const g of groupMarkets) {
        const candOrderbooks = await Promise.all(
          g.candidates.flatMap((c) => [
            api.getPredictionOrderbook(c.yes_token_id).catch(() => null),
            api.getPredictionOrderbook(c.no_token_id).catch(() => null),
          ])
        );

        let totalGroupVol = 0;
        const cands: PredictionCandidate[] = g.candidates.map((c, idx) => {
          const yesBook = candOrderbooks[idx * 2];
          const noBook = candOrderbooks[idx * 2 + 1];
          let prob = Math.round(100 / Math.max(g.candidates.length, 1));

          const yesBid = yesBook && yesBook.bids.length > 0 ? yesBook.bids[0].price_bps : null;
          const yesAsk = yesBook && yesBook.asks.length > 0 ? yesBook.asks[0].price_bps : null;

          if (yesBid !== null && yesAsk !== null) {
            prob = Math.round((yesBid + yesAsk) / 2);
          } else if (yesBid !== null) {
            prob = yesBid;
          } else if (yesAsk !== null) {
            prob = yesAsk;
          }

          if (yesBook) {
            const totalBidVol = yesBook.bids.reduce((acc, b) => acc + (b.price_bps * b.quantity) / 100, 0);
            const totalAskVol = yesBook.asks.reduce((acc, a) => acc + (a.price_bps * a.quantity) / 100, 0);
            totalGroupVol += totalBidVol + totalAskVol;
          }
          if (noBook) {
            const totalBidVol = noBook.bids.reduce((acc, b) => acc + (b.price_bps * b.quantity) / 100, 0);
            const totalAskVol = noBook.asks.reduce((acc, a) => acc + (a.price_bps * a.quantity) / 100, 0);
            totalGroupVol += totalBidVol + totalAskVol;
          }

          return {
            id: c.id,
            name: c.name,
            probability: prob,
            conditionId: c.condition_id,
            yesTokenId: c.yes_token_id,
            noTokenId: c.no_token_id,
          };
        });

        const winningCand = g.candidates.find((c) => c.id === g.resolved_candidate_id);
        const resolvedName = winningCand ? winningCand.name : (g.resolved_candidate_id || 'RESOLVED');

        list.push({
          id: g.id,
          title: g.title,
          category: g.category,
          description: g.description,
          endDate: 'Open',
          volumeMkr: Math.round(totalGroupVol),
          isGroup: true,
          candidates: cands,
          yesProbability: cands[0]?.probability || 50,
          noProbability: 100 - (cands[0]?.probability || 50),
          resolved: g.status === 'RESOLVED',
          resolutionOutcome: resolvedName,
          conditionId: g.candidates[0]?.condition_id || '0x0',
          questionId: g.candidates[0]?.question_id || '0x0',
          yesTokenId: g.candidates[0]?.yes_token_id || '0x1',
          noTokenId: g.candidates[0]?.no_token_id || '0x2',
        });
      }

      this.questions = list;
      if (this.questions.length > 0) {
        const existing = this.activeQuestion ? this.questions.find((q) => q.id === this.activeQuestion!.id) : null;
        this.activeQuestion = existing || this.questions[0];
      } else {
        this.activeQuestion = null;
      }
    } catch (err) {
      console.warn('Backend market fetch note:', err);
    }
  }

  private async initSmartAccount() {
    try {
      const state = await AccountAbstractionService.getSmartAccount();
      if (state == null) {
        this.connectedAddressDisplay = 'Login to trade';
        return
      }

      this.smartAccountFullAddress = state.smartAccountAddress;
      this.connectedAddressDisplay = `${state.smartAccountAddress.slice(0, 6)}...${state.smartAccountAddress.slice(-4)}`;

      if (this.unsubscribeBalance) {
        this.unsubscribeBalance();
        this.unsubscribeBalance = null;
      }

      if (
        this.smartAccountFullAddress &&
        this.smartAccountFullAddress !== '0x0000000000000000000000000000000000000000'
      ) {
        this.unsubscribeBalance = PredictionMarketContractService.subscribeToBalance(
          this.smartAccountFullAddress,
          (bal) => {
            this.userMkrBalance = Number(bal) || 0;
            this.updatePositionsDOM();
          }
        );
      }

      await this.fetchUserSharesAndOrders();
      this.updatePositionsDOM();
    } catch {
      // Offline fallback
    }
  }

  private async fetchUserSharesAndOrders() {
    if (
      !this.activeQuestion ||
      !this.smartAccountFullAddress ||
      this.smartAccountFullAddress === '0x0000000000000000000000000000000000000000'
    ) {
      return;
    }

    try {
      let yesTokenId = this.activeQuestion.yesTokenId;
      let noTokenId = this.activeQuestion.noTokenId;

      if (this.activeQuestion.isGroup && this.activeQuestion.candidates && this.activeQuestion.candidates.length > 0) {
        const cand = this.activeQuestion.candidates[this.selectedCandidateIndex] || this.activeQuestion.candidates[0];
        yesTokenId = cand.yesTokenId;
        noTokenId = cand.noTokenId;
      }

      const [data, orders] = await Promise.all([
        api.getUserBalances(this.smartAccountFullAddress).catch(() => ({ collateral_balance: 0, outcome_balances: {} })),
        api.getUserPredictionOrders(this.smartAccountFullAddress).catch(() => []),
      ]);

      this.userMkrBalance = Number(data.collateral_balance) || 0;

      const outcomes: Record<string, number> = data.outcome_balances || {};
      const findBal = (tid: string) => {
        if (!tid) return 0;
        const cleanTid = tid.trim().toLowerCase();
        for (const [k, v] of Object.entries(outcomes)) {
          const cleanK = k.trim().toLowerCase();
          if (cleanK === cleanTid) return Number(v) || 0;
          try {
            if (BigInt(cleanK) === BigInt(cleanTid)) return Number(v) || 0;
          } catch {
            // ignore parse error
          }
        }
        return 0;
      };

      this.userYesShares = findBal(yesTokenId);
      this.userNoShares = findBal(noTokenId);
      this.userOpenOrders = (orders as SignedOrderDTO[]).filter(
        (o) => o.status === 'OPEN' || o.status === 'PARTIALLY_FILLED'
      );
      this.updatePositionsDOM();
    } catch {
      // Non-blocking
    }
  }

  private startOrderbookPolling() {
    if (this.orderbookPollTimer) clearInterval(this.orderbookPollTimer);

    let pollCount = 0;
    const updateBook = async () => {
      if (!this.activeQuestion) return;
      const tokenId = this.getActiveTokenId();
      try {
        const depth = await api.getPredictionOrderbook(tokenId);
        this.orderbookDepth = depth;

        // Calculate dynamic probability from best bid/ask
        const bestBid = depth.bids.length > 0 ? depth.bids[0].price_bps : null;
        const bestAsk = depth.asks.length > 0 ? depth.asks[0].price_bps : null;
        let tokenProb: number | null = null;
        if (bestBid !== null && bestAsk !== null) {
          tokenProb = Math.round((bestBid + bestAsk) / 2);
        } else if (bestBid !== null) {
          tokenProb = bestBid;
        } else if (bestAsk !== null) {
          tokenProb = bestAsk;
        }

        if (tokenProb !== null) {
          if (this.activeQuestion.isGroup && this.activeQuestion.candidates) {
            const cand = this.activeQuestion.candidates[this.selectedCandidateIndex];
            if (cand) {
              cand.probability = this.selectedOutcome === 'YES' ? tokenProb : 100 - tokenProb;
            }
          } else {
            this.activeQuestion.yesProbability = this.selectedOutcome === 'YES' ? tokenProb : 100 - tokenProb;
            this.activeQuestion.noProbability = 100 - this.activeQuestion.yesProbability;
          }
        }

        this.updateOrderbookDOM();
        this.updateDynamicOddsDOM();

        // Refresh user balances and open orders periodically
        pollCount++;
        if (pollCount % 2 === 0) {
          await this.fetchUserSharesAndOrders();
        }
      } catch {
        // Non-blocking
      }
    };

    updateBook();
    this.orderbookPollTimer = setInterval(updateBook, 2500);
  }

  private getActiveTokenId(): string {
    if (!this.activeQuestion) return '0x0';
    if (this.activeQuestion.isGroup && this.activeQuestion.candidates && this.activeQuestion.candidates.length > 0) {
      const cand = this.activeQuestion.candidates[this.selectedCandidateIndex] || this.activeQuestion.candidates[0];
      return this.selectedOutcome === 'YES' ? cand.yesTokenId : cand.noTokenId;
    }
    return this.selectedOutcome === 'YES'
      ? this.activeQuestion.yesTokenId
      : this.activeQuestion.noTokenId;
  }

  private getTokenLabel(tokenId: string): string {
    if (!this.activeQuestion) return tokenId.slice(0, 8);
    if (this.activeQuestion.isGroup && this.activeQuestion.candidates) {
      for (const c of this.activeQuestion.candidates) {
        if (c.yesTokenId === tokenId) return `${c.name} (YES)`;
        if (c.noTokenId === tokenId) return `${c.name} (NO)`;
      }
    }
    if (this.activeQuestion.yesTokenId === tokenId) return 'YES';
    if (this.activeQuestion.noTokenId === tokenId) return 'NO';
    return tokenId.slice(0, 8);
  }

  private renderCreateMarketModalHtml(): string {
    const isGroup = this.createModalMode === 'GROUP';
    return `
      <div id="pm-create-modal" class="modal-backdrop hidden">
        <div class="modal-card ${isGroup ? 'modal-card-lg' : ''}">
          <div class="modal-header">
            <h3>Create Prediction Market</h3>
            <button class="modal-close" id="pm-close-create-modal" type="button" title="Close">✕</button>
          </div>
          <div class="modal-body">
            <!-- Market Type Selector Tabs -->
            <div class="modal-tabs" id="pm-modal-mode-tabs">
              <button type="button" class="modal-tab ${!isGroup ? 'active' : ''}" data-mode="BINARY">
                ⚡ Binary Market (Yes / No)
              </button>
              <button type="button" class="modal-tab ${isGroup ? 'active' : ''}" data-mode="GROUP">
                🌐 Multi-Outcome Group (NegRisk)
              </button>
            </div>

            <form id="pm-create-form" class="auth-form">
              <div class="form-group">
                <label for="new-pm-title">${isGroup ? 'Group Market Title' : 'Question Title'}</label>
                <input
                  type="text"
                  id="new-pm-title"
                  placeholder="${isGroup ? 'e.g. 2028 US Presidential Election Winner' : 'e.g. Will Bitcoin reach $150k in 2026?'}"
                  required
                />
              </div>

              <div class="form-group">
                <label for="new-pm-category">Category</label>
                <select id="new-pm-category">
                  <option value="Crypto">Crypto</option>
                  <option value="Tech">Tech</option>
                  <option value="Politics">Politics</option>
                  <option value="Finance">Finance</option>
                  <option value="Sports">Sports</option>
                  <option value="Culture">Culture</option>
                </select>
              </div>

              <div class="form-group">
                <label for="new-pm-desc">Description / Resolution Source</label>
                <textarea
                  id="new-pm-desc"
                  rows="2"
                  placeholder="${isGroup ? 'Resolves to whichever candidate official sources declare as winner...' : 'Resolves YES if official oracle price reaches target before end date...'}"
                ></textarea>
              </div>

              ${isGroup ? `
                <!-- Candidates / Multi-Outcome List -->
                <div class="form-group">
                  <div style="display: flex; justify-content: space-between; align-items: center;">
                    <label>Candidates / Outcomes (Minimum 2)</label>
                    <span style="font-size: 11px; color: var(--text-muted);" id="pm-cand-count-label">${this.createModalCandidates.length} Outcomes</span>
                  </div>
                  <div class="candidate-input-list" id="pm-candidate-input-list">
                    ${this.createModalCandidates.map((candName, idx) => `
                      <div class="candidate-input-row" data-idx="${idx}">
                        <span class="candidate-idx-badge">#${idx + 1}</span>
                        <input
                          type="text"
                          class="pm-candidate-name-input"
                          data-idx="${idx}"
                          placeholder="Candidate / Outcome ${idx + 1}"
                          value="${candName}"
                          required
                        />
                        <button
                          type="button"
                          class="btn-remove-candidate"
                          data-idx="${idx}"
                          title="Remove Outcome"
                          ${this.createModalCandidates.length <= 2 ? 'disabled' : ''}
                        >✕</button>
                      </div>
                    `).join('')}
                  </div>
                  <button type="button" class="btn-add-candidate" id="pm-add-candidate-btn">
                    <span>➕</span> Add Another Outcome
                  </button>
                </div>
              ` : ''}

              <button type="submit" class="btn btn-primary btn-block" id="pm-submit-create-btn" style="margin-top: 6px;" ${this.isCreatingMarket ? 'disabled' : ''}>
                ${this.isCreatingMarket ? '<span>Deploying & Registering on Chain...</span>' : `<span>Create ${isGroup ? 'Market Group' : 'Prediction Market'}</span>`}
              </button>
            </form>
          </div>
        </div>
      </div>
    `;
  }

  public render() {
    if (!this.activeQuestion) {
      this.container.innerHTML = `
        <div class="pm-terminal">
          <div class="pm-top-bar">
            <div class="pm-top-left">
              <div class="pm-faucet-group">
                <span class="mkr-balance-label">Collateral Balance:</span>
                <span class="mkr-balance-val" id="pm-user-balance">${this.userMkrBalance.toLocaleString()} MKR</span>
                <button class="btn btn-faucet" id="pm-mint-btn" title="Mint 1,000 MakarCoins on Polygon via backend operator">
                  <span>Mint 1,000 MakarCoins</span>
                </button>
                <button class="btn btn-outline btn-sm" id="pm-create-modal-btn" title="Create a new Prediction Market">
                  <span>➕ New Market</span>
                </button>
              </div>
            </div>
            <div class="pm-top-right">
              <div class="pm-account-pill">
                <span class="dot-green"></span>
                <span id="pm-wallet-addr" title="${this.smartAccountFullAddress}">
                  ${this.currentUser ? `@${this.currentUser.username} • ` : ''}${this.connectedAddressDisplay} (AA)
                </span>
              </div>
            </div>
          </div>
          <div class="empty-state" style="padding: 60px 20px; text-align: center; color: var(--text-secondary);">
            <div style="font-size: 36px; margin-bottom: 12px;">📊</div>
            <div style="font-size: 18px; font-weight: 600; margin-bottom: 8px; color: var(--text-primary);">No Prediction Markets Available</div>
            <p style="font-size: 14px; max-width: 440px; margin: 0 auto 20px auto; color: var(--text-secondary); line-height: 1.5;">
              There are currently no active prediction markets. Create a new decentralized prediction market to start trading!
            </p>
            <button class="btn btn-primary" id="pm-create-empty-btn">➕ Create First Prediction Market</button>
          </div>
          ${this.renderCreateMarketModalHtml()}
          <div id="pm-order-toast" class="pm-toast hidden"></div>
        </div>
      `;
      this.attachEventListeners();
      return;
    }

    const activeCand =
      this.activeQuestion.isGroup && this.activeQuestion.candidates
        ? this.activeQuestion.candidates[this.selectedCandidateIndex]
        : null;

    const currentProb = activeCand
      ? activeCand.probability
      : this.activeQuestion.yesProbability;
    const oppProb = 100 - currentProb;
    const activePrice = this.selectedOutcome === 'YES' ? currentProb : oppProb;

    const initialQty = 100;
    const initialTotalMkr = (activePrice * initialQty) / 100;
    const initialProfit = initialQty - initialTotalMkr;
    const initialPct = initialTotalMkr > 0 ? ((initialProfit / initialTotalMkr) * 100).toFixed(1) : '0';

    const costLabelText = this.currentTradeSide === 'BUY' ? 'Investment Amount:' : 'Shares to Sell:';
    const costValueText = this.currentTradeSide === 'BUY' ? `$${initialTotalMkr.toFixed(2)} MKR` : `${initialQty} shares`;
    const payoutLabelText = this.currentTradeSide === 'BUY' ? 'Potential Payout:' : 'Total Proceeds:';
    const payoutValueText = this.currentTradeSide === 'BUY' ? `$${initialQty.toFixed(2)} MKR` : `$${initialTotalMkr.toFixed(2)} MKR`;
    const profitLabelText = this.currentTradeSide === 'BUY' ? 'Max Profit:' : 'Price per Share:';
    const profitValueText = this.currentTradeSide === 'BUY' ? `+$${initialProfit.toFixed(2)} MKR (+${initialPct}%)` : `${activePrice}¢`;

    this.container.innerHTML = `
      <div class="pm-terminal">
        <!-- Top Prediction Market Bar -->
        <div class="pm-top-bar">
          <div class="pm-top-left">
            <div class="pm-faucet-group">
              <span class="mkr-balance-label">Collateral Balance:</span>
              <span class="mkr-balance-val" id="pm-user-balance">${this.userMkrBalance.toLocaleString()} MKR</span>
              <button class="btn btn-faucet" id="pm-mint-btn" title="Mint 1,000 MakarCoins on Polygon via backend operator">
                <span>Mint 1,000 MakarCoins</span>
              </button>
              <button class="btn btn-outline btn-sm" id="pm-create-modal-btn" title="Create a new Prediction Market">
                <span>➕ New Market</span>
              </button>
            </div>
          </div>
          <div class="pm-top-right">
            <div class="pm-account-pill">
              <span class="dot-green"></span>
              <span id="pm-wallet-addr" title="${this.smartAccountFullAddress}">
                ${this.currentUser ? `@${this.currentUser.username} • ` : ''}${this.connectedAddressDisplay} (AA)
              </span>
            </div>
          </div>
        </div>

        <!-- Main PM Grid -->
        <div class="pm-grid">
          <!-- Left Column: Markets List -->
          <div class="pm-markets-list">
            <div class="panel-header">
              <span class="panel-title">Prediction Markets</span>
              <span class="panel-subtitle">${this.questions.length} Active</span>
            </div>
            <div class="pm-cards-container">
              ${this.questions
        .map(
          (q) => `
                <div class="pm-card ${q.id === this.activeQuestion?.id ? 'active' : ''}" data-qid="${q.id}">
                  <div class="pm-card-cat">${q.category} • ${q.isGroup ? 'Group' : 'Binary'} • Closes ${q.endDate}</div>
                  <div class="pm-card-title">${q.title}</div>
                  <div class="pm-card-stats">
                    <div class="pm-prob-bar">
                      <div class="prob-yes-fill" style="width: ${q.yesProbability}%"></div>
                    </div>
                    <div class="pm-prob-text">
                      <span class="text-yes">${q.isGroup ? 'Leader: ' : 'YES '}${q.yesProbability}¢ (${q.yesProbability}%)</span>
                      <span class="text-no">${q.isGroup ? 'Other: ' : 'NO '}${q.noProbability}¢ (${q.noProbability}%)</span>
                    </div>
                  </div>
                  <div class="pm-card-footer">
                    <span>${q.volumeMkr > 0 ? `Vol: $${q.volumeMkr.toLocaleString()} MKR` : 'Active'}</span>
                    ${q.resolved ? `<span class="badge-resolved">Resolved: ${q.resolutionOutcome || 'YES'}</span>` : ''}
                  </div>
                </div>
              `
        )
        .join('')}
            </div>
          </div>

          <!-- Middle Column: Active Market Details & Trading -->
          <div class="pm-center-trade">
            <div class="pm-market-hero">
              <div class="pm-hero-header">
                <span class="hero-cat">${this.activeQuestion.category} ${this.activeQuestion.isGroup ? '• Multi-Outcome Group (NegRisk)' : '• Binary Market'}</span>
                <span class="hero-date">Closes ${this.activeQuestion.endDate}</span>
              </div>
              <h2 class="hero-title">${this.activeQuestion.title}</h2>
              <p class="hero-desc" style="font-size: 13px; color: var(--text-secondary); margin-bottom: 12px;">${this.activeQuestion.description}</p>

              ${this.activeQuestion.isGroup && this.activeQuestion.candidates
        ? `
                <!-- Multi-Candidate Matrix -->
                <div class="group-candidates-matrix">
                  <div class="matrix-label">Select Candidate Outcome:</div>
                  <div class="candidate-rows">
                    ${this.activeQuestion.candidates
          .map(
            (cand, idx) => `
                      <div class="cand-row ${idx === this.selectedCandidateIndex ? 'selected' : ''}" data-cand-idx="${idx}">
                        <div class="cand-name">${cand.name}</div>
                        <div class="cand-odds">
                          <span class="cand-prob">${cand.probability}%</span>
                          <span class="cand-price">${cand.probability}¢</span>
                        </div>
                      </div>
                    `
          )
          .join('')}
                  </div>
                </div>
              `
        : ''
      }
              
              <!-- Outcome Selection -->
              <div class="pm-hero-odds">
                <div class="odds-box odds-yes ${this.selectedOutcome === 'YES' ? 'selected' : ''}" id="btn-select-yes">
                  <div class="odds-label">YES ${activeCand ? `(${activeCand.name.split(' ')[0]})` : ''}</div>
                  <div class="odds-price">${currentProb}¢</div>
                  <div class="odds-sub">Win $1.00 MKR per share</div>
                </div>
                <div class="odds-box odds-no ${this.selectedOutcome === 'NO' ? 'selected' : ''}" id="btn-select-no">
                  <div class="odds-label">NO ${activeCand ? `(${activeCand.name.split(' ')[0]})` : ''}</div>
                  <div class="odds-price">${oppProb}¢</div>
                  <div class="odds-sub">Win $1.00 MKR per share</div>
                </div>
              </div>
            </div>

            <!-- Trade Execution Box -->
            ${this.activeQuestion.resolved
        ? `
              <div class="pm-trade-box pm-resolved-box" style="text-align: center; padding: 24px 16px;">
                <div style="font-size: 24px; margin-bottom: 8px;">⚖️</div>
                <div style="font-size: 16px; font-weight: 700; color: #2ed573; margin-bottom: 6px;">Market Resolved: ${this.activeQuestion.resolutionOutcome || 'RESOLVED'}</div>
                <div style="font-size: 13px; color: var(--text-muted); line-height: 1.5; margin-bottom: 16px;">
                  Trading has concluded. Winning position holders can redeem full collateral ($1.00 MKR per winning share) below.
                </div>
                <button class="btn btn-secondary btn-block" disabled style="opacity: 0.6; cursor: not-allowed;">
                  Trading Concluded
                </button>
              </div>
              `
        : `
              <div class="pm-trade-box">
                <div class="trade-box-header">
                  <span>Place EIP-712 Signed Limit Order</span>
                  <span class="gasless-pill">⚡ 0 Gas to Sign</span>
                </div>

                <!-- Buy / Sell Action Selector -->
                <div class="pm-side-toggle" style="display: flex; gap: 8px; margin-bottom: 14px;">
                  <button id="pm-side-buy-btn" class="btn ${this.currentTradeSide === 'BUY' ? 'btn-primary' : 'btn-outline'}" style="flex: 1; padding: 8px; font-weight: 700; ${this.currentTradeSide === 'BUY' ? 'background: #26a69a; border-color: #26a69a;' : ''}">
                    Buy ${this.selectedOutcome}
                  </button>
                  <button id="pm-side-sell-btn" class="btn ${this.currentTradeSide === 'SELL' ? 'btn-danger' : 'btn-outline'}" style="flex: 1; padding: 8px; font-weight: 700; ${this.currentTradeSide === 'SELL' ? 'background: #ef5350; border-color: #ef5350; color: #fff;' : ''}">
                    Sell ${this.selectedOutcome}
                  </button>
                </div>

                <!-- Quick Trade Preset Amounts -->
                <div class="quick-amounts-bar" style="display: flex; gap: 8px; margin-bottom: 12px;">
                  <button class="btn btn-outline btn-sm quick-amt-btn" data-amt="10">10 MKR</button>
                  <button class="btn btn-outline btn-sm quick-amt-btn" data-amt="50">50 MKR</button>
                  <button class="btn btn-outline btn-sm quick-amt-btn" data-amt="100">100 MKR</button>
                  <button class="btn btn-outline btn-sm quick-amt-btn" data-amt="MAX">Max</button>
                </div>

                <div class="trade-inputs">
                  <div class="input-group">
                    <label>Limit Price (${this.selectedOutcome})</label>
                    <div class="input-wrap">
                      <input type="number" id="pm-order-price" min="1" max="99" value="${activePrice}" />
                      <span class="unit">¢</span>
                    </div>
                  </div>

                  <div class="input-group">
                    <label>Shares Quantity</label>
                    <div class="input-wrap">
                      <input type="number" id="pm-order-qty" min="1" value="${initialQty}" />
                      <span class="unit">Shares</span>
                    </div>
                  </div>
                </div>

                <!-- Live Return Calculator -->
                <div class="pm-return-calc">
                  <div class="calc-row">
                    <span id="calc-cost-label">${costLabelText}</span>
                    <span class="val" id="calc-cost-val">${costValueText}</span>
                  </div>
                  <div class="calc-row">
                    <span id="calc-payout-label">${payoutLabelText}</span>
                    <span class="val text-green" id="calc-payout-val">${payoutValueText}</span>
                  </div>
                  <div class="calc-row">
                    <span id="calc-profit-label">${profitLabelText}</span>
                    <span class="val text-green" id="calc-profit-val">${profitValueText}</span>
                  </div>
                </div>

                <button class="btn btn-primary btn-block btn-trade" id="pm-place-order-btn">
                  <span>Sign & Place Order</span>
                </button>
              </div>
            `
      }

            <!-- Testnet Resolution Simulator Box -->
            <div class="pm-resolution-box">
              <div class="res-header">
                <span>Testnet Oracle Resolution Simulator</span>
                <span class="badge-testnet">Devnet Oracle</span>
              </div>
              <div class="res-desc">
                Resolve this condition on-chain using the operator TestOracle wallet to test market settlement and winning payout redemption.
              </div>
              <div class="res-actions">
                ${this.activeQuestion.isGroup && this.activeQuestion.candidates
        ? `
                    <select id="pm-group-winner-select" class="btn btn-outline" style="flex: 1; background: var(--bg-panel); color: #fff; padding: 6px 10px;">
                      ${this.activeQuestion.candidates
          .map(
            (c) => `
                        <option value="${c.id}">${c.name}</option>
                      `
          )
          .join('')}
                    </select>
                    <button class="btn btn-outline btn-sm pm-resolve-btn" data-res="YES" id="pm-resolve-group-btn" style="border-color: var(--gold); color: var(--gold);">
                      Declare Winner & Resolve
                    </button>
                  `
        : `
                    <button class="btn btn-outline btn-sm pm-resolve-btn" data-res="YES" id="pm-resolve-yes-btn" style="border-color: #26a69a; color: #26a69a;">
                      Resolve YES
                    </button>
                    <button class="btn btn-outline btn-sm pm-resolve-btn" data-res="NO" id="pm-resolve-no-btn" style="border-color: #ef5350; color: #ef5350;">
                      Resolve NO
                    </button>
                  `
      }
              </div>
            </div>
          </div>

          <!-- Right Column: Order Book Depth & Positions -->
          <div class="pm-right-col">
            <!-- Live Outcome Orderbook -->
            <div class="panel pm-book-panel">
              <div class="panel-header">
                <div>
                  <span class="panel-title">Live Order Book</span>
                  <span class="panel-subtitle" id="pm-book-subtitle">${this.selectedOutcome} Tokens</span>
                </div>
                <div class="book-depth-metric">
                  <span class="spread-tag" id="pm-book-spread">Spread: 0¢</span>
                </div>
              </div>
              <div class="orderbook-table-header">
                <span>Price</span>
                <span class="text-right">Shares</span>
                <span class="text-right">Total ($)</span>
              </div>
              <div class="orderbook-rows asks-rows" id="pm-book-asks">
                <div class="empty-state" style="padding: 12px; font-size: 11px; text-align: center; color: var(--text-secondary);">No resting asks</div>
              </div>
              <div class="orderbook-mid-bar">
                <span class="mid-price-value" id="pm-mid-price">${activePrice}¢</span>
                <span class="mid-price-label">Mid Price</span>
              </div>
              <div class="orderbook-rows bids-rows" id="pm-book-bids">
                <div class="empty-state" style="padding: 12px; font-size: 11px; text-align: center; color: var(--text-secondary);">No resting bids</div>
              </div>
            </div>

            <!-- Outcome Positions & Redeem -->
            <div class="panel pm-positions-panel">
              <div class="panel-header">
                <span class="panel-title">My Smart Account Positions</span>
              </div>
              <div class="pm-positions-content">
                <div class="pos-item">
                  <div class="pos-header">
                    <span class="pos-sym" id="pm-pos-sym">${activeCand ? `${activeCand.name} (${this.activeQuestion.title.slice(0, 15)}...)` : this.activeQuestion.title.slice(0, 20) + '...'}</span>
                    <span class="badge-pos" id="pm-pos-shares">${this.userYesShares} YES / ${this.userNoShares} NO</span>
                  </div>
                  <div class="pos-details">
                    <span id="pm-pos-collateral">Collateral Backing: $${(this.userYesShares + this.userNoShares).toFixed(2)} MKR</span>
                    <span class="${this.activeQuestion.resolved ? 'text-green' : 'text-gold'}">
                      ${this.activeQuestion.resolved ? 'Status: Resolved' : 'Status: Trading Open'}
                    </span>
                  </div>
                  <button class="btn btn-outline btn-block btn-sm btn-redeem" id="pm-redeem-btn" ${!this.activeQuestion.resolved || (this.userYesShares === 0 && this.userNoShares === 0) ? 'disabled' : ''}>
                    ${this.activeQuestion.resolved ? (this.userYesShares > 0 || this.userNoShares > 0 ? 'Redeem Payout' : 'Redeemed / No Shares') : 'Redeem Payout (Upon Resolution)'}
                  </button>
                </div>

                <!-- Open Orders Section -->
                <div id="pm-open-orders-container">
                  ${this.renderOpenOrdersHtml()}
                </div>
              </div>
            </div>
          </div>
        </div>

        ${this.renderCreateMarketModalHtml()}
      </div>
    `;

    this.attachEventListeners();
    this.updateOrderbookDOM();
  }

  private renderOpenOrdersHtml(): string {
    if (this.userOpenOrders.length === 0) return '';
    return `
      <div class="pm-open-orders-section" style="margin-top: 12px; border-top: 1px solid var(--border-color); padding-top: 8px;">
        <div style="font-size: 11px; font-weight: 600; color: var(--text-secondary); margin-bottom: 6px;">Active Resting Orders:</div>
        ${this.userOpenOrders
        .map(
          (o) => {
            const isPartial = o.status === 'PARTIALLY_FILLED' || (o.filled_quantity > 0 && o.filled_quantity < o.quantity);
            const remainingQty = o.quantity - (o.filled_quantity || 0);
            const qtyText = isPartial
              ? `${remainingQty}/${o.quantity} shares remaining (${Math.round(((o.filled_quantity || 0) / o.quantity) * 100)}% filled)`
              : `${o.quantity} shares`;

            return `
          <div style="display: flex; justify-content: space-between; align-items: center; font-size: 12px; margin-bottom: 4px; background: rgba(255,255,255,0.03); padding: 6px 8px; border-radius: 4px;">
            <div>
              <span style="font-weight: 700; color: ${o.side === 'BUY' ? '#26a69a' : '#ef5350'}; margin-right: 6px;">${o.side}</span>
              <span style="font-weight: 500;">${this.getTokenLabel(o.token_id)}</span>
              <span style="color: var(--text-secondary); margin-left: 6px;">${qtyText} @ ${o.price_bps}¢</span>
              ${isPartial ? `<span class="badge" style="margin-left: 4px; font-size: 9px; padding: 1px 4px; background: rgba(255, 179, 0, 0.2); color: #ffb300; border-radius: 2px;">PARTIAL</span>` : ''}
            </div>
            <button class="btn btn-cancel-pm-order" data-order-id="${o.id}" style="padding: 2px 6px; font-size: 10px; background: rgba(239, 83, 80, 0.2); color: #ef5350; border: none; border-radius: 3px; cursor: pointer;">Cancel</button>
          </div>
        `;
          }
        )
        .join('')}
      </div>
    `;
  }

  private updatePositionsDOM() {
    const symEl = this.container.querySelector('#pm-pos-sym');
    const sharesEl = this.container.querySelector('#pm-pos-shares');
    const collEl = this.container.querySelector('#pm-pos-collateral');
    const ordersContainer = this.container.querySelector('#pm-open-orders-container');
    const redeemBtn = this.container.querySelector('#pm-redeem-btn') as HTMLButtonElement | null;
    const balEls = this.container.querySelectorAll('#pm-user-balance, .mkr-balance-val');
    const walletEl = this.container.querySelector('#pm-wallet-addr');

    balEls.forEach((el) => {
      el.textContent = `${this.userMkrBalance.toLocaleString()} MKR`;
    });

    if (walletEl) {
      walletEl.textContent = `${this.currentUser ? `@${this.currentUser.username} • ` : ''}${this.connectedAddressDisplay} (AA)`;
      walletEl.setAttribute('title', this.smartAccountFullAddress);
    }

    if (this.activeQuestion) {
      const activeCand =
        this.activeQuestion.isGroup && this.activeQuestion.candidates
          ? this.activeQuestion.candidates[this.selectedCandidateIndex]
          : null;
      if (symEl) {
        symEl.textContent = activeCand
          ? `${activeCand.name} (${this.activeQuestion.title.slice(0, 15)}...)`
          : `${this.activeQuestion.title.slice(0, 20)}...`;
      }

      if (redeemBtn) {
        const hasShares = this.userYesShares > 0 || this.userNoShares > 0;
        redeemBtn.disabled = !this.activeQuestion.resolved || !hasShares;
        redeemBtn.textContent = this.activeQuestion.resolved
          ? hasShares
            ? 'Redeem Payout'
            : 'Redeemed / No Shares'
          : 'Redeem Payout (Upon Resolution)';
      }
    }

    if (sharesEl) {
      sharesEl.textContent = `${this.userYesShares} YES / ${this.userNoShares} NO`;
    }

    if (collEl) {
      collEl.textContent = `Collateral Backing: $${(this.userYesShares + this.userNoShares).toFixed(2)} MKR`;
    }

    if (ordersContainer) {
      ordersContainer.innerHTML = this.renderOpenOrdersHtml();
      this.attachCancelOrderListeners();
    }
  }

  private updateOrderbookDOM() {
    if (!this.orderbookDepth) return;
    const asksEl = this.container.querySelector('#pm-book-asks');
    const bidsEl = this.container.querySelector('#pm-book-bids');
    const midPriceEl = this.container.querySelector('#pm-mid-price');

    const bestBid = this.orderbookDepth.bids.length > 0 ? this.orderbookDepth.bids[0].price_bps : null;
    const bestAsk = this.orderbookDepth.asks.length > 0 ? this.orderbookDepth.asks[0].price_bps : null;
    let midVal = '--';
    if (bestBid !== null && bestAsk !== null) {
      midVal = `${Math.round((bestBid + bestAsk) / 2)}¢`;
    } else if (bestBid !== null) {
      midVal = `${bestBid}¢`;
    } else if (bestAsk !== null) {
      midVal = `${bestAsk}¢`;
    } else if (this.activeQuestion) {
      const activeCand =
        this.activeQuestion.isGroup && this.activeQuestion.candidates
          ? this.activeQuestion.candidates[this.selectedCandidateIndex]
          : null;
      const prob = activeCand ? activeCand.probability : this.activeQuestion.yesProbability;
      const price = this.selectedOutcome === 'YES' ? prob : 100 - prob;
      midVal = `${price}¢`;
    }

    if (midPriceEl) {
      midPriceEl.textContent = midVal;
    }

    if (asksEl) {
      if (this.orderbookDepth.asks.length > 0) {
        asksEl.innerHTML = this.orderbookDepth.asks
          .slice(0, 5)
          .map(
            (a) => `
          <div class="orderbook-row ask-row">
            <span>${a.price_bps}¢</span>
            <span class="text-right">${a.quantity.toLocaleString()}</span>
            <span class="text-right">$${((a.price_bps * a.quantity) / 100).toFixed(2)}</span>
          </div>
        `
          )
          .join('');
      } else {
        asksEl.innerHTML = `<div class="empty-state" style="padding: 12px; font-size: 11px; text-align: center; color: var(--color-text-secondary);">No resting asks</div>`;
      }
    }

    if (bidsEl) {
      if (this.orderbookDepth.bids.length > 0) {
        bidsEl.innerHTML = this.orderbookDepth.bids
          .slice(0, 5)
          .map(
            (b) => `
          <div class="orderbook-row bid-row">
            <span>${b.price_bps}¢</span>
            <span class="text-right">${b.quantity.toLocaleString()}</span>
            <span class="text-right">$${((b.price_bps * b.quantity) / 100).toFixed(2)}</span>
          </div>
        `
          )
          .join('');
      } else {
        bidsEl.innerHTML = `<div class="empty-state" style="padding: 12px; font-size: 11px; text-align: center; color: var(--color-text-secondary);">No resting bids</div>`;
      }
    }
  }

  private updateDynamicOddsDOM() {
    if (!this.activeQuestion) return;

    const activeCand =
      this.activeQuestion.isGroup && this.activeQuestion.candidates
        ? this.activeQuestion.candidates[this.selectedCandidateIndex]
        : null;

    const currentProb = activeCand
      ? activeCand.probability
      : this.activeQuestion.yesProbability;
    const oppProb = 100 - currentProb;

    // Update hero YES / NO odds box prices
    const yesPriceEl = this.container.querySelector('#btn-select-yes .odds-price');
    const noPriceEl = this.container.querySelector('#btn-select-no .odds-price');
    if (yesPriceEl) yesPriceEl.textContent = `${currentProb}¢`;
    if (noPriceEl) noPriceEl.textContent = `${oppProb}¢`;

    // Update candidate row probabilities in group matrix
    if (this.activeQuestion.isGroup && this.activeQuestion.candidates) {
      this.activeQuestion.candidates.forEach((cand, idx) => {
        const row = this.container.querySelector(`.cand-row[data-cand-idx="${idx}"]`);
        if (row) {
          const probEl = row.querySelector('.cand-prob');
          const priceEl = row.querySelector('.cand-price');
          if (probEl) probEl.textContent = `${cand.probability}%`;
          if (priceEl) priceEl.textContent = `${cand.probability}¢`;
        }
      });
    }

    // Update active market card in left column
    const activeCard = this.container.querySelector(`.pm-card[data-qid="${this.activeQuestion.id}"]`);
    if (activeCard) {
      const yesFill = activeCard.querySelector('.prob-yes-fill') as HTMLElement;
      const textYes = activeCard.querySelector('.text-yes');
      const textNo = activeCard.querySelector('.text-no');

      if (yesFill) yesFill.style.width = `${this.activeQuestion.yesProbability}%`;
      if (textYes) {
        textYes.textContent = `${this.activeQuestion.isGroup ? 'Leader: ' : 'YES '}${this.activeQuestion.yesProbability}¢ (${this.activeQuestion.yesProbability}%)`;
      }
      if (textNo) {
        textNo.textContent = `${this.activeQuestion.isGroup ? 'Other: ' : 'NO '}${this.activeQuestion.noProbability}¢ (${this.activeQuestion.noProbability}%)`;
      }
    }
  }

  private attachCancelOrderListeners() {
    this.container.querySelectorAll('.btn-cancel-pm-order').forEach((btn) => {
      btn.addEventListener('click', async (e) => {
        e.stopPropagation();
        const orderId = (btn as HTMLElement).dataset.orderId;
        if (!orderId) return;

        try {
          await PredictionMarketContractService.cancelPredictionOrder(orderId);
          this.showToast('Order cancelled successfully!');
          await this.fetchUserSharesAndOrders();
        } catch (err: any) {
          this.showToast(`Cancel failed: ${err.message}`);
        }
      });
    });
  }

  private attachEventListeners() {
    // Select market card
    this.container.querySelectorAll('.pm-card').forEach((card) => {
      card.addEventListener('click', async () => {
        const qid = (card as HTMLElement).dataset.qid;
        const found = this.questions.find((q) => q.id === qid);
        if (found && found.id !== this.activeQuestion?.id) {
          this.activeQuestion = found;
          this.selectedCandidateIndex = 0;
          this.render();
          this.startOrderbookPolling();
          await this.fetchUserSharesAndOrders();
        }
      });
    });

    // Select Candidate in Group Market
    this.container.querySelectorAll('.cand-row').forEach((row) => {
      row.addEventListener('click', async () => {
        const idx = parseInt((row as HTMLElement).dataset.candIdx || '0', 10);
        if (this.selectedCandidateIndex !== idx) {
          this.selectedCandidateIndex = idx;
          this.render();
          this.startOrderbookPolling();
          await this.fetchUserSharesAndOrders();
        }
      });
    });

    // Select YES / NO Outcome
    const yesBtn = this.container.querySelector('#btn-select-yes');
    const noBtn = this.container.querySelector('#btn-select-no');
    if (yesBtn && noBtn) {
      yesBtn.addEventListener('click', () => {
        if (this.selectedOutcome !== 'YES') {
          this.selectedOutcome = 'YES';
          this.startOrderbookPolling();
          this.render();
        }
      });
      noBtn.addEventListener('click', () => {
        if (this.selectedOutcome !== 'NO') {
          this.selectedOutcome = 'NO';
          this.startOrderbookPolling();
          this.render();
        }
      });
    }

    // Buy / Sell Tabs
    const buyBtn = this.container.querySelector('#pm-side-buy-btn');
    const sellBtn = this.container.querySelector('#pm-side-sell-btn');
    if (buyBtn && sellBtn) {
      buyBtn.addEventListener('click', () => {
        if (this.currentTradeSide !== 'BUY') {
          this.currentTradeSide = 'BUY';
          this.render();
        }
      });
      sellBtn.addEventListener('click', () => {
        if (this.currentTradeSide !== 'SELL') {
          this.currentTradeSide = 'SELL';
          this.render();
        }
      });
    }

    // Quick Amounts
    this.container.querySelectorAll('.quick-amt-btn').forEach((btn) => {
      btn.addEventListener('click', () => {
        const amtStr = (btn as HTMLElement).dataset.amt;
        const priceInput = this.container.querySelector('#pm-order-price') as HTMLInputElement;
        const qtyInput = this.container.querySelector('#pm-order-qty') as HTMLInputElement;
        const price = parseInt(priceInput?.value || '50', 10) || 50;

        let targetDollars = 50;
        if (amtStr === 'MAX') {
          targetDollars = Math.max(1, Math.min(this.userMkrBalance || 100, 10000));
        } else {
          targetDollars = parseInt(amtStr || '50', 10);
        }

        const calculatedQty = Math.max(1, Math.floor((targetDollars * 100) / price));
        if (qtyInput) {
          qtyInput.value = calculatedQty.toString();
          qtyInput.dispatchEvent(new Event('input'));
        }
      });
    });

    // Faucet Mint Button
    const mintBtn = this.container.querySelector('#pm-mint-btn');
    if (mintBtn) {
      mintBtn.addEventListener('click', async () => {
        mintBtn.setAttribute('disabled', 'true');
        mintBtn.innerHTML = '<span>Minting 1,000 MKR...</span>';
        try {
          const res = await PredictionMarketContractService.mintMakarCoins(1000n * 10n ** 18n);
          this.showToast(`🎉 Minted ${res.amount.toLocaleString()} MakarCoins! TX: ${res.txHash.slice(0, 10)}...`);
          this.render();
        } catch (err: any) {
          this.showToast(`❌ Faucet error: ${err?.message || 'Failed to mint MakarCoins'}`);
          this.render();
        }
      });
    }

    // Price / Qty calculation
    const priceInput = this.container.querySelector('#pm-order-price') as HTMLInputElement;
    const qtyInput = this.container.querySelector('#pm-order-qty') as HTMLInputElement;
    const updateCalc = () => {
      const price = parseInt(priceInput?.value || '50', 10);
      const qty = parseInt(qtyInput?.value || '100', 10);
      const totalMkr = (price * qty) / 100;

      const costEl = this.container.querySelector('#calc-cost');
      const payoutEl = this.container.querySelector('#calc-payout');
      const profitEl = this.container.querySelector('#calc-profit');
      const costLabel = this.container.querySelector('#calc-cost-label');
      const payoutLabel = this.container.querySelector('#calc-payout-label');
      const profitLabel = this.container.querySelector('#calc-profit-label');

      if (this.currentTradeSide === 'BUY') {
        if (costLabel) costLabel.textContent = 'Investment Amount:';
        if (payoutLabel) payoutLabel.textContent = 'Potential Payout:';
        if (profitLabel) profitLabel.textContent = 'Max Profit:';

        const profit = qty - totalMkr;
        const pct = totalMkr > 0 ? ((profit / totalMkr) * 100).toFixed(1) : '0';

        if (costEl) costEl.textContent = `$${totalMkr.toFixed(2)} MKR`;
        if (payoutEl) payoutEl.textContent = `$${qty.toFixed(2)} MKR`;
        if (profitEl) profitEl.textContent = `+$${profit.toFixed(2)} MKR (+${pct}%)`;
      } else {
        if (costLabel) costLabel.textContent = 'Shares to Sell:';
        if (payoutLabel) payoutLabel.textContent = 'Total Proceeds:';
        if (profitLabel) profitLabel.textContent = 'Price per Share:';

        if (costEl) costEl.textContent = `${qty} shares`;
        if (payoutEl) payoutEl.textContent = `$${totalMkr.toFixed(2)} MKR`;
        if (profitEl) profitEl.textContent = `${price}¢`;
      }
    };

    priceInput?.addEventListener('input', updateCalc);
    qtyInput?.addEventListener('input', updateCalc);

    // Submit Order Button with real EIP-712 Signing
    const submitBtn = this.container.querySelector('#pm-place-order-btn');
    if (submitBtn) {
      submitBtn.addEventListener('click', async () => {
        if (!this.activeQuestion) return;
        if (this.activeQuestion.resolved) {
          this.showToast('Trading is closed: This market is already resolved.');
          return;
        }

        const price = parseInt(priceInput?.value || '50', 10);
        const qty = parseInt(qtyInput?.value || '100', 10);
        const side = this.currentTradeSide === 'BUY' ? 0 : 1; // 0 = BUY, 1 = SELL
        const sideStr = this.currentTradeSide; // 'BUY' | 'SELL'
        const tokenId = this.getActiveTokenId();

        // Pre-trade balance check
        if (sideStr === 'BUY') {
          const requiredCollateral = (price * qty) / 100;
          const currentCollateral = this.userMkrBalance ?? 0;
          if (currentCollateral < requiredCollateral) {
            this.showToast(
              `Insufficient MakarCoin: You have ${currentCollateral.toFixed(2)} MKR, but ${requiredCollateral.toFixed(2)} MKR is required. Request free tokens from the faucet (Button in the header)!`
            );
            return;
          }
        } else {
          const outcomeBalance =
            this.selectedOutcome === 'YES' ? this.userYesShares : this.userNoShares;
          if (outcomeBalance < qty) {
            this.showToast(
              `Insufficient shares: You have ${outcomeBalance.toFixed(0)} ${this.selectedOutcome} shares, but ${qty} shares are required for this SELL order.`
            );
            return;
          }
        }

        submitBtn.setAttribute('disabled', 'true');
        submitBtn.innerHTML = '<span>Preparing Account...</span>';

        try {
          const signerAccount = Web3AuthService.getAccount();
          if (signerAccount == null) {
            return;
          }

          // Ensure AA smart account is deployed through factory before first trade and get authoritative address
          const deployedSmartAccount = await AccountAbstractionService.ensureAccountDeployed(signerAccount.address as `0x${string}`);
          if (deployedSmartAccount && deployedSmartAccount !== '0x0000000000000000000000000000000000000000') {
            this.smartAccountFullAddress = deployedSmartAccount;
          }

          submitBtn.innerHTML = '<span>Signing EIP-712 Typed Data...</span>';
          const makerAddress =
            this.smartAccountFullAddress &&
              this.smartAccountFullAddress !== '0x0000000000000000000000000000000000000000'
              ? this.smartAccountFullAddress
              : signerAccount.address;
          const nonce = BigInt(Math.floor(Date.now() / 1000));
          const expiration = BigInt(Math.floor(Date.now() / 1000) + 86400 * 30);
          const makerAmount =
            side === 0
              ? BigInt(price) * BigInt(qty) * 10n ** 16n
              : BigInt(qty) * 10n ** 18n;
          const takerAmount =
            side === 0
              ? BigInt(qty) * 10n ** 18n
              : BigInt(price) * BigInt(qty) * 10n ** 16n;

          const signature = await Web3AuthService.signTypedData({
            domain: {
              name: 'PredictionMarketExchange',
              version: '1',
              chainId: addresses.chainId,
              verifyingContract: addresses.ctfExchange as `0x${string}`,
            },
            types: {
              Order: [
                { name: 'maker', type: 'address' },
                { name: 'taker', type: 'address' },
                { name: 'tokenId', type: 'uint256' },
                { name: 'makerAmount', type: 'uint256' },
                { name: 'takerAmount', type: 'uint256' },
                { name: 'side', type: 'uint8' },
                { name: 'feeRateBps', type: 'uint256' },
                { name: 'nonce', type: 'uint256' },
                { name: 'expiration', type: 'uint256' },
              ],
            },
            primaryType: 'Order',
            message: {
              maker: makerAddress,
              taker: '0x0000000000000000000000000000000000000000',
              tokenId: BigInt(tokenId.startsWith('0x') ? tokenId : `0x${tokenId}`),
              makerAmount,
              takerAmount,
              side,
              feeRateBps: 0n,
              nonce,
              expiration,
            },
          });

          // Submit to Rust backend CLOB
          const orderData = await api.placePredictionOrder({
            market_id: this.activeQuestion.id,
            price_bps: price,
            quantity: qty,
            order: {
              maker: makerAddress,
              taker: '0x0000000000000000000000000000000000000000',
              token_id: tokenId,
              maker_amount: makerAmount.toString(),
              taker_amount: takerAmount.toString(),
              side: sideStr,
              fee_rate_bps: 0,
              nonce: Number(nonce),
              expiration: Number(expiration),
              signature,
            },
          });

          this.showToast(
            `🚀 Order Placed! ${sideStr} ${this.selectedOutcome} @ ${price}¢ submitted to CLOB (Status: ${orderData.status})!`
          );
          PredictionMarketContractService.triggerBalanceRefresh(this.smartAccountFullAddress);
          await this.fetchUserSharesAndOrders();
          this.render();
        } catch (err: any) {
          this.showToast(`❌ Error placing order: ${err?.message || 'Unknown error'}`);
          this.render();
        }
      });
    }

    // Cancel order buttons
    this.attachCancelOrderListeners();

    // Resolution Buttons
    this.container.querySelectorAll('.pm-resolve-btn').forEach((btn) => {
      btn.addEventListener('click', async () => {
        if (!this.activeQuestion) return;
        const outcome = (btn as HTMLElement).dataset.res || 'YES';

        btn.textContent = 'Resolving...';

        // Resolve via backend operator
        try {
          if (
            this.activeQuestion.isGroup &&
            this.activeQuestion.candidates &&
            this.activeQuestion.candidates.length > 0
          ) {
            const selectEl = this.container.querySelector('#pm-group-winner-select') as HTMLSelectElement | null;
            const winnerId = selectEl?.value || this.activeQuestion.candidates[0].id;
            const winningCand = this.activeQuestion.candidates.find((c) => c.id === winnerId);

            await api.resolvePredictionMarketGroup(this.activeQuestion.id, winnerId);
            this.activeQuestion.resolutionOutcome = winningCand ? winningCand.name : 'RESOLVED';
          } else {
            const formattedOutcome = outcome === 'VOID' ? 'VOID' : outcome === 'NO' ? 'NO' : 'YES';
            await api.resolvePredictionMarket(this.activeQuestion.id, formattedOutcome);
            this.activeQuestion.resolutionOutcome = formattedOutcome;
          }
          this.activeQuestion.resolved = true;
          this.showToast(`⚖️ Market Resolved to "${this.activeQuestion.resolutionOutcome}"! Payouts now redeemable.`);
          await this.fetchMarketsFromBackend();
          await this.fetchUserSharesAndOrders();
          this.render();
        } catch (err: any) {
          this.showToast(`❌ Resolution failed: ${err?.message || 'Unknown error'}`);
          this.render();
        }
      });
    });

    // Redeem Button
    const redeemBtn = this.container.querySelector('#pm-redeem-btn') as HTMLButtonElement | null;
    if (redeemBtn && this.activeQuestion?.resolved) {
      redeemBtn.addEventListener('click', async () => {
        if (this.userYesShares === 0 && this.userNoShares === 0) return;
        redeemBtn.disabled = true;
        redeemBtn.innerHTML = '<span>⏳ Redeeming via CTF.redeemPositions()...</span>';
        try {
          const activeCand =
            this.activeQuestion!.isGroup && this.activeQuestion!.candidates
              ? this.activeQuestion!.candidates[this.selectedCandidateIndex]
              : null;
          const conditionIdToRedeem =
            this.activeQuestion!.isGroup && activeCand
              ? activeCand.conditionId || this.activeQuestion!.conditionId
              : this.activeQuestion!.conditionId;

          const txHash = await PredictionMarketContractService.redeemWinningPositions(
            conditionIdToRedeem
          );
          const shortHash = `${txHash.slice(0, 10)}...${txHash.slice(-6)}`;
          this.showToast(
            `🎉 Successfully Redeemed Winning Payout for MakarCoin Collateral! TX: ${shortHash}`
          );
          // Explicitly zero out redeemed shares immediately in local state
          this.userYesShares = 0;
          this.userNoShares = 0;
          this.updatePositionsDOM();
          await this.fetchUserSharesAndOrders();
          this.render();
        } catch (err: any) {
          this.showToast(`❌ Redemption failed: ${err?.message || 'Failed to redeem payout'}`);
          this.render();
        }
      });
    }

    // Create Market Modal Events
    this.setupCreateMarketModalEvents();
  }

  private setupCreateMarketModalEvents() {
    const createModal = this.container.querySelector('#pm-create-modal') as HTMLElement | null;
    const openCreateBtn = this.container.querySelector('#pm-create-modal-btn');
    const openCreateEmptyBtn = this.container.querySelector('#pm-create-empty-btn');
    const closeCreateBtn = this.container.querySelector('#pm-close-create-modal');
    const createForm = this.container.querySelector('#pm-create-form') as HTMLFormElement | null;
    const modeTabs = this.container.querySelectorAll('#pm-modal-mode-tabs .modal-tab');
    const addCandidateBtn = this.container.querySelector('#pm-add-candidate-btn');

    const openModal = () => {
      createModal?.classList.remove('hidden');
    };

    const closeModal = () => {
      createModal?.classList.add('hidden');
    };

    openCreateBtn?.addEventListener('click', openModal);
    openCreateEmptyBtn?.addEventListener('click', openModal);
    closeCreateBtn?.addEventListener('click', closeModal);

    createModal?.addEventListener('click', (e) => {
      if (e.target === createModal) {
        closeModal();
      }
    });

    modeTabs.forEach((tab) => {
      tab.addEventListener('click', () => {
        const mode = tab.getAttribute('data-mode') as 'BINARY' | 'GROUP';
        if (mode && mode !== this.createModalMode) {
          const titleInput = this.container.querySelector('#new-pm-title') as HTMLInputElement | null;
          const catSelect = this.container.querySelector('#new-pm-category') as HTMLSelectElement | null;
          const descInput = this.container.querySelector('#new-pm-desc') as HTMLTextAreaElement | null;
          const curTitle = titleInput?.value || '';
          const curCat = catSelect?.value || 'Crypto';
          const curDesc = descInput?.value || '';

          this.syncCandidateInputs();
          this.createModalMode = mode;
          this.render();

          const newModal = this.container.querySelector('#pm-create-modal');
          newModal?.classList.remove('hidden');
          const newTitleInput = this.container.querySelector('#new-pm-title') as HTMLInputElement | null;
          const newCatSelect = this.container.querySelector('#new-pm-category') as HTMLSelectElement | null;
          const newDescInput = this.container.querySelector('#new-pm-desc') as HTMLTextAreaElement | null;
          if (newTitleInput) newTitleInput.value = curTitle;
          if (newCatSelect) newCatSelect.value = curCat;
          if (newDescInput) newDescInput.value = curDesc;
        }
      });
    });

    addCandidateBtn?.addEventListener('click', () => {
      this.syncCandidateInputs();
      this.createModalCandidates.push(`Candidate ${this.createModalCandidates.length + 1}`);
      this.rerenderCandidatesContainer();
    });

    const candList = this.container.querySelector('#pm-candidate-input-list');
    candList?.addEventListener('click', (e) => {
      const target = e.target as HTMLElement;
      if (target.classList.contains('btn-remove-candidate') || target.closest('.btn-remove-candidate')) {
        const btn = target.classList.contains('btn-remove-candidate') ? target : target.closest('.btn-remove-candidate')!;
        const idx = parseInt(btn.getAttribute('data-idx') || '-1', 10);
        if (idx >= 0 && this.createModalCandidates.length > 2) {
          this.syncCandidateInputs();
          this.createModalCandidates.splice(idx, 1);
          this.rerenderCandidatesContainer();
        }
      }
    });

    candList?.addEventListener('input', (e) => {
      const target = e.target as HTMLInputElement;
      if (target.classList.contains('pm-candidate-name-input')) {
        const idx = parseInt(target.getAttribute('data-idx') || '-1', 10);
        if (idx >= 0 && idx < this.createModalCandidates.length) {
          this.createModalCandidates[idx] = target.value;
        }
      }
    });

    createForm?.addEventListener('submit', async (e) => {
      e.preventDefault();
      const titleInput = this.container.querySelector('#new-pm-title') as HTMLInputElement;
      const catSelect = this.container.querySelector('#new-pm-category') as HTMLSelectElement;
      const descInput = this.container.querySelector('#new-pm-desc') as HTMLTextAreaElement;

      const title = titleInput.value.trim();
      const category = catSelect.value;
      const description = descInput.value.trim();

      if (!title) {
        alert('Please enter a market title.');
        return;
      }

      this.isCreatingMarket = true;
      const submitBtn = this.container.querySelector('#pm-submit-create-btn') as HTMLButtonElement | null;
      if (submitBtn) {
        submitBtn.disabled = true;
        submitBtn.innerHTML = '<span>⏳ Deploying On-Chain & Registering...</span>';
      }

      try {
        if (this.createModalMode === 'GROUP') {
          this.syncCandidateInputs();
          const validCandidates = this.createModalCandidates
            .map((c) => c.trim())
            .filter((c) => c.length > 0);

          if (validCandidates.length < 2) {
            alert('A market group must contain at least 2 non-empty outcomes/candidates.');
            this.isCreatingMarket = false;
            if (submitBtn) {
              submitBtn.disabled = false;
              submitBtn.innerHTML = '<span>🚀 Create Market Group</span>';
            }
            return;
          }

          const res = await api.createPredictionMarketGroup({
            market_id: '',
            title,
            category,
            description,
            candidates: validCandidates.map((name) => ({
              name,
              question_id: '',
              condition_id: '',
              yes_token_id: '',
              no_token_id: '',
            })),
          });

          closeModal();
          this.showToast(`🎉 Market Group "${title}" created with ${validCandidates.length} outcomes!`);
          await this.fetchMarketsFromBackend();
          const createdQ = this.questions.find((q) => q.id === res.id || q.title === title);
          if (createdQ) {
            this.activeQuestion = createdQ;
          }
          this.render();
        } else {
          const res = await api.createPredictionMarket({
            title,
            category,
            description,
            oracle_address: addresses.testOracle,
            question_id: '',
            condition_id: '',
            yes_token_id: '',
            no_token_id: '',
            end_date: new Date(Date.now() + 86400000 * 90).toISOString(),
          });

          closeModal();
          this.showToast(`🎉 Binary Market "${title}" Created on-chain!`);
          await this.fetchMarketsFromBackend();
          const createdQ = this.questions.find((q) => q.id === res.id || q.title === title);
          if (createdQ) {
            this.activeQuestion = createdQ;
          }
          this.render();
        }
      } catch (err: any) {
        alert(`Failed to create market: ${err?.message || err}`);
      } finally {
        this.isCreatingMarket = false;
      }
    });
  }

  private syncCandidateInputs() {
    const inputs = this.container.querySelectorAll('.pm-candidate-name-input') as NodeListOf<HTMLInputElement>;
    inputs.forEach((inp) => {
      const idx = parseInt(inp.getAttribute('data-idx') || '-1', 10);
      if (idx >= 0 && idx < this.createModalCandidates.length) {
        this.createModalCandidates[idx] = inp.value;
      }
    });
  }

  private rerenderCandidatesContainer() {
    const candList = this.container.querySelector('#pm-candidate-input-list');
    const countLabel = this.container.querySelector('#pm-cand-count-label');
    if (countLabel) {
      countLabel.textContent = `${this.createModalCandidates.length} Outcomes`;
    }
    if (candList) {
      candList.innerHTML = this.createModalCandidates
        .map(
          (candName, idx) => `
        <div class="candidate-input-row" data-idx="${idx}">
          <span class="candidate-idx-badge">#${idx + 1}</span>
          <input
            type="text"
            class="pm-candidate-name-input"
            data-idx="${idx}"
            placeholder="Candidate / Outcome ${idx + 1}"
            value="${candName}"
            required
          />
          <button
            type="button"
            class="btn-remove-candidate"
            data-idx="${idx}"
            title="Remove Outcome"
            ${this.createModalCandidates.length <= 2 ? 'disabled' : ''}
          >✕</button>
        </div>
      `
        )
        .join('');
    }
  }

  private showToast(msg: string) {
    const toast = this.container.querySelector('#pm-order-toast');
    if (toast) {
      toast.textContent = msg;
      toast.classList.remove('hidden');
      setTimeout(() => {
        toast.classList.add('hidden');
      }, 5000);
    }
  }
}

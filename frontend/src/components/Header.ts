import { UserResponse } from '../services/api';
import { WsStatus } from '../services/websocket';
import { Web3AuthService } from '../services/web3AuthService';
import { AccountAbstractionService } from '../services/accountAbstraction';

export class HeaderComponent {
  private onAuthChange?: (user: UserResponse | null) => void;
  private currentUser: UserResponse | null = null;
  private smartAccountAddress: string = '';

  constructor(
    _: string,
    __: (symbol: string) => void,
    onAuthChange?: (user: UserResponse | null) => void
  ) {
    this.onAuthChange = onAuthChange;
    this.init();
  }

  public getCurrentUser(): UserResponse | null {
    return this.currentUser;
  }

  private init() {
    this.setupAuth();
  }

  public updateStats(midPrice: number, bestBid?: number, bestAsk?: number) {
    const midEl = document.getElementById('mid-price-stat');
    const bidEl = document.getElementById('best-bid-stat');
    const askEl = document.getElementById('best-ask-stat');

    if (midEl) {
      midEl.textContent = midPrice > 0 ? `$${(midPrice / 100).toFixed(2)}` : '--';
    }
    if (bidEl) {
      bidEl.textContent = bestBid ? `$${(bestBid / 100).toFixed(2)}` : '--';
    }
    if (askEl) {
      askEl.textContent = bestAsk ? `$${(bestAsk / 100).toFixed(2)}` : '--';
    }
  }

  public updateWsStatus(status: WsStatus) {
    const statusPill = document.getElementById('ws-status')!;
    const statusText = document.getElementById('ws-status-text')!;

    statusPill.className = 'status-pill';
    if (status === 'connected') {
      statusPill.classList.add('status-connected');
      statusText.textContent = 'Live';
    } else if (status === 'connecting') {
      statusPill.classList.add('status-disconnected');
      statusText.textContent = 'Connecting...';
    } else {
      statusPill.classList.add('status-disconnected');
      statusText.textContent = 'Disconnected';
    }
  }

  private async setupAuth() {
    const modal = document.getElementById('auth-modal')!;
    const modalClose = document.getElementById('modal-close-btn')!;
    const web3authLoginBtn = document.getElementById('web3auth-login-btn');
    const injectedLoginBtn = document.getElementById('injected-login-btn');
    const feedback = document.getElementById('auth-feedback')!;

    const openModal = () => {
      modal.classList.remove('hidden');
      feedback.className = 'auth-feedback hidden';
      feedback.textContent = '';
    };

    const closeModal = () => {
      modal.classList.add('hidden');
    };

    document.getElementById('login-btn')?.addEventListener('click', openModal);
    modalClose?.addEventListener('click', closeModal);
    modal?.addEventListener('click', (e) => {
      if (e.target === modal) closeModal();
    });

    // Web3Auth Social Login Button
    web3authLoginBtn?.addEventListener('click', async () => {
      try {
        feedback.className = 'auth-feedback';
        feedback.textContent = 'Connecting to Web3Auth...';
        const account = await Web3AuthService.connect();
        if (account) {
          await this.syncSession();
          closeModal();
        }
      } catch (err: any) {
        feedback.className = 'auth-feedback error';
        feedback.textContent = err?.message || 'Web3Auth connection failed';
      }
    });

    // Injected / MetaMask Login Button
    injectedLoginBtn?.addEventListener('click', async () => {
      try {
        feedback.className = 'auth-feedback';
        feedback.textContent = 'Connecting external wallet...';
        const account = await Web3AuthService.connectInjected();
        if (account) {
          await this.syncSession();
          closeModal();
        } else {
          feedback.className = 'auth-feedback error';
          feedback.textContent = 'No injected wallet found (e.g. MetaMask).';
        }
      } catch (err: any) {
        feedback.className = 'auth-feedback error';
        feedback.textContent = err?.message || 'Wallet connection failed';
      }
    });

    // Subscribe to Web3Auth State Changes
    Web3AuthService.onStateChange(async (state) => {
      if (state.isConnected) {
        await this.syncSession();
      } else {
        this.currentUser = null;
        this.renderUserBadge();
        if (this.onAuthChange) this.onAuthChange(null);
      }
    });

    // Auto-init Web3Auth on load
    Web3AuthService.init().catch(() => { });
  }

  private async syncSession() {
    const authState = Web3AuthService.getState();
    if (!authState.isConnected) return;

    const aaState = await AccountAbstractionService.getSmartAccount();
    if (!aaState) return;
    this.smartAccountAddress = `${aaState.smartAccountAddress.slice(0, 6)}...${aaState.smartAccountAddress.slice(-4)}`;

    this.currentUser = {
      id: authState.address,
      username: authState.username || `trader_${authState.address.slice(2, 8).toLowerCase()}`,
      api_key: authState.address,
      address: authState.address,
      created_at: Date.now(),
    };

    this.renderUserBadge();
    if (this.onAuthChange) this.onAuthChange(this.currentUser);
  }

  private renderUserBadge() {
    const authSection = document.getElementById('auth-section')!;
    const authState = Web3AuthService.getState();

    if (authState.isConnected) {
      const eoa = authState.address;
      const shortEoa = `${eoa.slice(0, 6)}...${eoa.slice(-4)}`;
      const walletType = authState.walletType === 'injected' ? 'MetaMask' : 'Web3Auth';
      const displayName = authState.username || shortEoa;

      authSection.innerHTML = `
        <div class="user-badge" style="display: flex; align-items: center; gap: 8px;">
          <span>🌐</span>
          <span class="user-name">@${displayName}</span>
          <span class="wallet-badge" title="Signer EOA: ${eoa} | AA Account: ${this.smartAccountAddress}" style="background: rgba(41, 98, 255, 0.15); color: #82b1ff; font-size: 11px; font-family: monospace; padding: 2px 6px; border-radius: 4px; border: 1px solid rgba(41, 98, 255, 0.3);">
            🔑 ${shortEoa} (${walletType})
          </span>
          <button id="logout-btn" class="btn-logout" title="Logout" style="background: transparent; border: none; color: #ff5252; cursor: pointer; padding: 2px 6px;">✕</button>
        </div>
      `;

      document.getElementById('logout-btn')?.addEventListener('click', async () => {
        await Web3AuthService.disconnect();
        AccountAbstractionService.clearCache();
        this.currentUser = null;
        if (this.onAuthChange) this.onAuthChange(null);
        this.renderUserBadge();
      });
    } else {
      authSection.innerHTML = `
        <button id="login-btn" class="btn btn-primary">
          <span class="btn-icon">⚡</span> Connect Wallet
        </button>
      `;
      document.getElementById('login-btn')?.addEventListener('click', () => {
        document.getElementById('auth-modal')?.classList.remove('hidden');
      });
    }
  }
}

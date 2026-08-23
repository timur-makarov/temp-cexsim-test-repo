// Prediction Market Contract Service (Backend-Routed Smart Contract Interactions)

import { AccountAbstractionService } from './accountAbstraction';
import { api } from './api';

export interface FaucetMintResult {
  txHash: string;
  amount: number;
  recipient: string;
}

export class PredictionMarketContractService {
  private static balanceListeners: Map<string, Array<(balance: number) => void>> = new Map();
  private static outcomeListeners: Map<string, Array<(balance: number) => void>> = new Map();
  private static cachedBalances: Map<string, { collateral: number; outcomes: Record<string, number> }> = new Map();
  private static pollingInterval: any = null;

  private static isZeroAddress(address: string): boolean {
    if (!address) return true;
    const clean = address.trim().toLowerCase();
    return clean === '' || clean === '0x0' || clean === '0x0000000000000000000000000000000000000000';
  }

  /**
   * Read MakarCoin ERC-20 collateral balance via backend API
   */
  public static async getMakarCoinBalance(accountAddress: string): Promise<number> {
    if (this.isZeroAddress(accountAddress)) return 0;
    try {
      const data = await api.getUserBalances(accountAddress);
      this.cachedBalances.set(accountAddress.toLowerCase(), {
        collateral: data.collateral_balance,
        outcomes: data.outcome_balances || {},
      });
      return data.collateral_balance;
    } catch {
      return 0;
    }
  }

  /**
   * Read Conditional Token balance (YES / NO shares) via backend API
   */
  public static async getOutcomeTokenBalance(
    accountAddress: string,
    tokenId: string
  ): Promise<number> {
    if (this.isZeroAddress(accountAddress) || !tokenId) return 0;
    try {
      const data = await api.getUserBalances(accountAddress);
      const outcomes = data.outcome_balances || {};
      this.cachedBalances.set(accountAddress.toLowerCase(), {
        collateral: data.collateral_balance,
        outcomes,
      });
      const outcomeKey = Object.keys(outcomes).find(
        (k) => k.toLowerCase() === tokenId.toLowerCase()
      );
      return outcomeKey !== undefined ? outcomes[outcomeKey] : (outcomes[tokenId] ?? 0);
    } catch {
      return 0;
    }
  }

  /**
   * Request sponsored MakarCoin faucet minting via backend operator
   */
  public static async mintMakarCoins(
    amountWei: bigint = 1000n * 10n ** 18n
  ): Promise<FaucetMintResult> {
    const smartAccount = await AccountAbstractionService.getSmartAccount();
    if (!smartAccount) throw new Error('No smart account found');
    const recipient = smartAccount.smartAccountAddress;
    const amountTokens = Number(amountWei / 10n ** 18n);

    try {
      const data = await api.requestFaucet(recipient, amountTokens);
      this.clearCache(recipient);
      this.triggerBalanceRefresh(recipient);
      return {
        txHash: data.tx_hash,
        amount: data.amount,
        recipient: data.recipient,
      };
    } catch (err) {
      console.error('Backend faucet request error:', err);
      throw err;
    }
  }

  /**
   * Clear cached balances to force fresh API queries
   */
  public static clearCache(accountAddress?: string) {
    if (accountAddress) {
      this.cachedBalances.delete(accountAddress.toLowerCase());
    } else {
      this.cachedBalances.clear();
    }
  }

  /**
   * Redeem winning outcome position tokens for MakarCoin collateral via backend operator
   */
  public static async redeemWinningPositions(
    conditionId: string,
    indexSets: number[] = [1, 2]
  ): Promise<string> {
    const state = await AccountAbstractionService.getSmartAccount();
    if (!state) throw new Error('No smart account found');
    const recipient = state.smartAccountAddress;
    try {
      const res = await api.redeemPredictionMarketPositions(
        conditionId,
        recipient,
        indexSets
      );
      this.clearCache(recipient);
      this.triggerBalanceRefresh(recipient);
      return res.tx_hash;
    } catch (err) {
      console.error('Redemption error:', err);
      throw err;
    }
  }

  /**
   * Subscribe to live balance updates for an address via backend polling
   */
  public static subscribeToBalance(
    address: string,
    callback: (balance: number) => void
  ): () => void {
    if (this.isZeroAddress(address)) {
      callback(0);
      return () => { };
    }

    const addrKey = address.toLowerCase();
    const list = this.balanceListeners.get(addrKey) || [];
    list.push(callback);
    this.balanceListeners.set(addrKey, list);

    this.getMakarCoinBalance(address).then(callback);

    if (!this.pollingInterval) {
      this.pollingInterval = setInterval(async () => {
        if (this.balanceListeners.size === 0 && this.outcomeListeners.size === 0) {
          if (this.pollingInterval) {
            clearInterval(this.pollingInterval);
            this.pollingInterval = null;
          }
          return;
        }

        for (const [addr, callbacks] of this.balanceListeners.entries()) {
          if (this.isZeroAddress(addr) || callbacks.length === 0) continue;
          try {
            const data = await api.getUserBalances(addr);
            const outcomes = data.outcome_balances || {};
            this.cachedBalances.set(addr, {
              collateral: data.collateral_balance,
              outcomes,
            });
            for (const cb of callbacks) cb(data.collateral_balance);

            // Notify outcome listeners for this address
            for (const [key, outcomeCallbacks] of this.outcomeListeners.entries()) {
              if (key.startsWith(`${addr}_`)) {
                const tokenId = key.slice(addr.length + 1);
                const outcomeKey = Object.keys(outcomes).find(
                  (k) => k.toLowerCase() === tokenId.toLowerCase()
                );
                const outcomeBal = outcomeKey !== undefined ? outcomes[outcomeKey] : (outcomes[tokenId] || 0);
                for (const ocb of outcomeCallbacks) ocb(outcomeBal);
              }
            }
          } catch {
            // offline
          }
        }
      }, 3000);
    }

    return () => {
      const cur = this.balanceListeners.get(addrKey) || [];
      const updated = cur.filter((c) => c !== callback);
      if (updated.length === 0) {
        this.balanceListeners.delete(addrKey);
      } else {
        this.balanceListeners.set(addrKey, updated);
      }
      if (this.balanceListeners.size === 0 && this.outcomeListeners.size === 0 && this.pollingInterval) {
        clearInterval(this.pollingInterval);
        this.pollingInterval = null;
      }
    };
  }

  public static subscribeToOutcomeBalance(
    address: string,
    tokenId: string,
    callback: (balance: number) => void
  ): () => void {
    if (this.isZeroAddress(address) || !tokenId) {
      callback(0);
      return () => { };
    }

    const key = `${address.toLowerCase()}_${tokenId.toLowerCase()}`;
    const list = this.outcomeListeners.get(key) || [];
    list.push(callback);
    this.outcomeListeners.set(key, list);

    this.getOutcomeTokenBalance(address, tokenId).then(callback);

    return () => {
      const cur = this.outcomeListeners.get(key) || [];
      const updated = cur.filter((c) => c !== callback);
      if (updated.length === 0) {
        this.outcomeListeners.delete(key);
      } else {
        this.outcomeListeners.set(key, updated);
      }
    };
  }

  public static triggerBalanceRefresh(address: string) {
    if (this.isZeroAddress(address)) return;
    const addrKey = address.toLowerCase();
    this.clearCache(address);

    api.getUserBalances(address).then((data) => {
      const outcomes = data.outcome_balances || {};
      this.cachedBalances.set(addrKey, {
        collateral: data.collateral_balance,
        outcomes,
      });

      const callbacks = this.balanceListeners.get(addrKey);
      if (callbacks) {
        for (const cb of callbacks) cb(data.collateral_balance);
      }

      for (const [key, outcomeCallbacks] of this.outcomeListeners.entries()) {
        if (key.startsWith(`${addrKey}_`)) {
          const tokenId = key.slice(addrKey.length + 1);
          const outcomeKey = Object.keys(outcomes).find(
            (k) => k.toLowerCase() === tokenId.toLowerCase()
          );
          const outcomeBal = outcomeKey !== undefined ? outcomes[outcomeKey] : (outcomes[tokenId] || 0);
          for (const ocb of outcomeCallbacks) ocb(outcomeBal);
        }
      }
    }).catch(() => { });
  }
}

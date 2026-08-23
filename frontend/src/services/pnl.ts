import { TradeResponse } from './api';

export interface PositionMetrics {
  symbol: string;
  netPosition: number;        // in whole units (contracts/tokens)
  avgEntryPrice: number;      // in integer cents (e.g. 5000000 = $50,000.00)
  markPrice: number;          // in integer cents
  unrealizedPnlCents: number; // in integer cents
  unrealizedPnlPct: number;   // e.g. 5.25 for +5.25%
  realizedPnlCents: number;   // in integer cents
  totalBuyQty: number;
  totalSellQty: number;
}

export function calculatePositionMetrics(
  userId: string,
  symbol: string,
  trades: TradeResponse[],
  markPriceCents: number
): PositionMetrics {
  let netPosition = 0;
  let totalBuyQty = 0;
  let totalBuyCostCents = 0;
  let totalSellQty = 0;
  let totalSellRevenueCents = 0;

  // Filter trades for this symbol and sort chronologically ASC
  const symbolTrades = trades
    .filter((t) => t.symbol.toUpperCase() === symbol.toUpperCase())
    .sort((a, b) => a.created_at - b.created_at);

  let realizedPnlCents = 0;
  let runningCostBasisCents = 0;
  let runningHoldingQty = 0;

  for (const trade of symbolTrades) {
    const isBuyer = trade.buyer_user_id === userId;
    const isSeller = trade.seller_user_id === userId;

    if (isBuyer) {
      netPosition += trade.quantity;
      totalBuyQty += trade.quantity;
      totalBuyCostCents += trade.price * trade.quantity;

      runningCostBasisCents += trade.price * trade.quantity;
      runningHoldingQty += trade.quantity;
    }

    if (isSeller) {
      netPosition -= trade.quantity;
      totalSellQty += trade.quantity;
      totalSellRevenueCents += trade.price * trade.quantity;

      // Realize PnL against current average cost basis if we held inventory
      if (runningHoldingQty > 0) {
        const avgCostAtTime = runningCostBasisCents / runningHoldingQty;
        const closedQty = Math.min(trade.quantity, runningHoldingQty);
        realizedPnlCents += Math.round((trade.price - avgCostAtTime) * closedQty);

        runningHoldingQty -= closedQty;
        runningCostBasisCents = Math.max(0, runningCostBasisCents - avgCostAtTime * closedQty);
      } else {
        // Short / flat sale
        realizedPnlCents += Math.round((trade.price - (markPriceCents || trade.price)) * trade.quantity);
      }
    }
  }

  // Volume-weighted average entry price
  const avgEntryPrice = totalBuyQty > 0 ? Math.round(totalBuyCostCents / totalBuyQty) : 0;

  // Unrealized PnL based on current net position and live mark price
  let unrealizedPnlCents = 0;
  let unrealizedPnlPct = 0;

  if (netPosition !== 0 && markPriceCents > 0) {
    if (avgEntryPrice > 0) {
      unrealizedPnlCents = Math.round(netPosition * (markPriceCents - avgEntryPrice));
      unrealizedPnlPct = ((markPriceCents - avgEntryPrice) / avgEntryPrice) * 100;
    } else {
      unrealizedPnlCents = 0;
      unrealizedPnlPct = 0;
    }
  }

  return {
    symbol,
    netPosition,
    avgEntryPrice,
    markPrice: markPriceCents,
    unrealizedPnlCents,
    unrealizedPnlPct,
    realizedPnlCents,
    totalBuyQty,
    totalSellQty,
  };
}

export function formatCurrencyCents(cents: number): string {
  const dollars = cents / 100;
  const isNegative = dollars < 0;
  const abs = Math.abs(dollars);
  const formatted = abs.toLocaleString('en-US', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
  return `${isNegative ? '-' : ''}$${formatted}`;
}

export function formatPercent(pct: number): string {
  const prefix = pct > 0 ? '+' : '';
  return `${prefix}${pct.toFixed(2)}%`;
}

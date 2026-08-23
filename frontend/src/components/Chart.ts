import {
  createChart,
  IChartApi,
  ISeriesApi,
  CandlestickData,
  Time,
  ColorType,
  CrosshairMode,
  CandlestickSeries
} from 'lightweight-charts';
import { api, TradeResponse } from '../services/api';

export class ChartComponent {
  private container: HTMLElement;
  private chart: IChartApi | null = null;
  private candleSeries: ISeriesApi<'Candlestick'> | null = null;
  private currentSymbol: string;
  private currentInterval = '1m';
  private currentCandle: CandlestickData<Time> | null = null;
  private isLoading = false;

  constructor(containerId: string, initialSymbol: string) {
    this.container = document.getElementById(containerId)!;
    this.currentSymbol = initialSymbol;
    this.initChart();
    this.setupTimeframeButtons();
    this.loadHistoricalData();
  }

  private initChart() {
    this.chart = createChart(this.container, {
      layout: {
        background: { type: ColorType.Solid, color: '#131722' },
        textColor: '#848e9c',
        fontFamily: "'JetBrains Mono', monospace",
        fontSize: 11,
      },
      grid: {
        vertLines: { color: 'rgba(255, 255, 255, 0.03)' },
        horzLines: { color: 'rgba(255, 255, 255, 0.03)' },
      },
      crosshair: {
        mode: CrosshairMode.Normal,
        vertLine: {
          color: 'rgba(240, 185, 11, 0.4)',
          width: 1,
          style: 3,
          labelBackgroundColor: '#242834',
        },
        horzLine: {
          color: 'rgba(240, 185, 11, 0.4)',
          width: 1,
          style: 3,
          labelBackgroundColor: '#242834',
        },
      },
      rightPriceScale: {
        borderColor: '#242834',
        scaleMargins: {
          top: 0.1,
          bottom: 0.1,
        },
      },
      timeScale: {
        borderColor: '#242834',
        timeVisible: true,
        secondsVisible: true,
      },
    });

    this.candleSeries = this.chart.addSeries(CandlestickSeries, {
      upColor: '#0ecb81',
      downColor: '#f6465d',
      borderVisible: false,
      wickUpColor: '#0ecb81',
      wickDownColor: '#f6465d',
    });

    // Resize observer
    const resizeObserver = new ResizeObserver((entries) => {
      if (entries.length === 0 || !entries[0].contentRect) return;
      const { width, height } = entries[0].contentRect;
      this.chart?.applyOptions({ width, height });
    });
    resizeObserver.observe(this.container);

    // Crosshair legend update
    const legendEl = document.getElementById('chart-ohlc-display');
    this.chart.subscribeCrosshairMove((param) => {
      if (!legendEl) return;
      if (
        param.point === undefined ||
        !param.time ||
        param.point.x < 0 ||
        param.point.x > this.container.clientWidth ||
        param.point.y < 0 ||
        param.point.y > this.container.clientHeight
      ) {
        if (this.currentCandle) {
          legendEl.innerHTML = this.formatOhlc(this.currentCandle);
        } else {
          legendEl.textContent = 'Hover over candles for OHLCV';
        }
      } else {
        const data = param.seriesData.get(this.candleSeries!) as CandlestickData<Time>;
        if (data) {
          legendEl.innerHTML = this.formatOhlc(data);
        }
      }
    });
  }

  private formatOhlc(c: CandlestickData<Time>): string {
    const isUp = c.close >= c.open;
    const colorClass = isUp ? 'text-green' : 'text-red';
    return `O: <span class="${colorClass}">${c.open.toFixed(2)}</span> H: <span class="${colorClass}">${c.high.toFixed(2)}</span> L: <span class="${colorClass}">${c.low.toFixed(2)}</span> C: <span class="${colorClass}">${c.close.toFixed(2)}</span>`;
  }

  private setupTimeframeButtons() {
    const buttons = document.querySelectorAll<HTMLButtonElement>('.tf-btn');
    buttons.forEach((btn) => {
      btn.addEventListener('click', async () => {
        const interval = btn.getAttribute('data-interval');
        if (!interval || interval === this.currentInterval || this.isLoading) return;
        this.isLoading = true;
        this.currentInterval = interval;
        buttons.forEach((b) => b.classList.remove('active'));
        btn.classList.add('active');
        try {
          await this.loadHistoricalData();
        } finally {
          this.isLoading = false;
        }
      });
    });
  }

  public async setSymbol(symbol: string) {
    if (this.currentSymbol === symbol) return;
    this.currentSymbol = symbol;
    await this.loadHistoricalData();
  }

  public async loadHistoricalData() {
    if (!this.candleSeries) return;

    try {
      const nowSec = Math.floor(Date.now() / 1000);
      const startSec = nowSec - 3600 * 4; // last 4 hours
      const candles = await api.getChartData(
        this.currentSymbol,
        startSec,
        nowSec,
        this.currentInterval
      );

      const chartData: CandlestickData<Time>[] = candles.map((c) => ({
        time: c.time as Time,
        open: c.open,
        high: c.high,
        low: c.low,
        close: c.close,
      }));

      this.candleSeries.setData(chartData);

      if (chartData.length > 0) {
        this.currentCandle = chartData[chartData.length - 1];
        const legendEl = document.getElementById('chart-ohlc-display');
        if (legendEl) {
          legendEl.innerHTML = this.formatOhlc(this.currentCandle);
        }
      }

      this.chart?.timeScale().fitContent();
    } catch (err) {
      console.warn('Failed to load chart data:', err);
    }
  }

  public onNewTrades(trades: TradeResponse[]) {
    if (!this.candleSeries || trades.length === 0) return;

    const intervalSecs = this.getIntervalSeconds(this.currentInterval);

    for (const trade of trades) {
      const tradeSec = Math.floor(trade.created_at / 1000);
      const bucketTime = Math.floor(tradeSec / intervalSecs) * intervalSecs;
      const price = trade.price / 100.0;

      if (this.currentCandle && (this.currentCandle.time as number) === bucketTime) {
        this.currentCandle.high = Math.max(this.currentCandle.high, price);
        this.currentCandle.low = Math.min(this.currentCandle.low, price);
        this.currentCandle.close = price;
      } else {
        this.currentCandle = {
          time: bucketTime as Time,
          open: price,
          high: price,
          low: price,
          close: price,
        };
      }

      this.candleSeries.update(this.currentCandle);
    }

    if (this.currentCandle) {
      const legendEl = document.getElementById('chart-ohlc-display');
      if (legendEl) {
        legendEl.innerHTML = this.formatOhlc(this.currentCandle);
      }
    }
  }

  private getIntervalSeconds(intervalStr: string): number {
    switch (intervalStr) {
      case '1s': return 1;
      case '5s': return 5;
      case '1m': return 60;
      case '5m': return 300;
      case '1h': return 3600;
      default: return 60;
    }
  }
}

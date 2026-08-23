import { HeaderComponent } from './components/Header';
import { ChartComponent } from './components/Chart';
import { OrderBookComponent } from './components/OrderBook';
import { RecentTradesComponent } from './components/RecentTrades';
import { OrderFormComponent } from './components/OrderForm';
import { PositionsDockComponent } from './components/PositionsDock';
import { PredictionMarketsComponent } from './components/PredictionMarkets';
import { MarketWebSocket, UserWebSocket } from './services/websocket';
import { UserResponse, WsSnapshotPayload } from './services/api';

class App {
  private currentSymbol = 'BTC-USD';
  private header: HeaderComponent;
  private chart: ChartComponent;
  private orderBook: OrderBookComponent;
  private recentTrades: RecentTradesComponent;
  private orderForm: OrderFormComponent;
  private positionsDock: PositionsDockComponent;
  private predictionMarkets: PredictionMarketsComponent | null = null;
  private ws: MarketWebSocket;
  private userWs: UserWebSocket | null = null;

  constructor() {
    this.orderBook = new OrderBookComponent();
    this.recentTrades = new RecentTradesComponent();
    this.chart = new ChartComponent('chart-container', this.currentSymbol);
    this.positionsDock = new PositionsDockComponent(this.currentSymbol);

    this.orderForm = new OrderFormComponent(this.currentSymbol, () => {
      this.positionsDock.refreshData();
    });

    this.header = new HeaderComponent(
      this.currentSymbol,
      (newSymbol) => this.handleSymbolChange(newSymbol),
      (user) => this.handleUserChange(user)
    );

    // Initial user sync if already logged in
    const initialUser = this.header.getCurrentUser();
    if (initialUser) {
      this.handleUserChange(initialUser);
    }

    this.ws = new MarketWebSocket(
      this.currentSymbol,
      (data) => this.handleSnapshot(data),
      (status) => this.header.updateWsStatus(status)
    );

    this.initNavigationTabs();
  }

  private initNavigationTabs() {
    const spotTab = document.getElementById('tab-spot-markets');
    const pmTab = document.getElementById('tab-pred-markets');
    const spotContainer = document.getElementById('spot-app-container');
    const pmContainer = document.getElementById('pm-app-container');

    if (!spotTab || !pmTab || !spotContainer || !pmContainer) return;

    spotTab.addEventListener('click', () => {
      spotTab.classList.add('active');
      pmTab.classList.remove('active');
      spotContainer.classList.remove('hidden');
      pmContainer.classList.add('hidden');
    });

    pmTab.addEventListener('click', () => {
      pmTab.classList.add('active');
      spotTab.classList.remove('active');
      spotContainer.classList.add('hidden');
      pmContainer.classList.remove('hidden');

      if (!this.predictionMarkets) {
        this.predictionMarkets = new PredictionMarketsComponent(pmContainer, this.header.getCurrentUser());
      }
    });
  }

  private handleUserChange(user: UserResponse | null) {
    this.orderForm.setUser(user);
    this.positionsDock.setUser(user);
    if (this.predictionMarkets) {
      this.predictionMarkets.setUser(user);
    }

    if (user) {
      const authKey = user.api_key || user.address || user.id;
      if (this.userWs) {
        this.userWs.setApiKey(authKey);
      } else {
        this.userWs = new UserWebSocket(authKey, (snapshot) => {
          this.positionsDock.updateUserSnapshot(snapshot);
        });
      }
    } else {
      if (this.userWs) {
        this.userWs.destroy();
        this.userWs = null;
      }
    }
  }

  private handleSnapshot(data: WsSnapshotPayload) {
    if (data.symbol !== this.currentSymbol) return;

    this.orderBook.updateDepth(data.depth);
    this.recentTrades.updateTrades(data.trades);
    this.chart.onNewTrades(data.trades);

    const bestBid = data.depth.bids.length > 0 ? data.depth.bids[0].price : undefined;
    const bestAsk = data.depth.asks.length > 0 ? data.depth.asks[0].price : undefined;
    this.header.updateStats(data.depth.mid_price, bestBid, bestAsk);

    // Update real-time Mark Price in Positions Dock and Order Form
    this.orderForm.updateMarketPrices(data.depth.mid_price, bestBid, bestAsk);
    this.positionsDock.updateMarkPrice(data.depth.mid_price);
  }

  private handleSymbolChange(symbol: string) {
    this.currentSymbol = symbol;
    this.chart.setSymbol(symbol);
    this.ws.setSymbol(symbol);
    this.orderForm.setSymbol(symbol);
    this.positionsDock.setSymbol(symbol);
  }
}

document.addEventListener('DOMContentLoaded', () => {
  new App();
});

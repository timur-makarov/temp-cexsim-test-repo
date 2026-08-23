import { WsSnapshotPayload, WsUserSnapshotPayload } from './api';

export type WsStatus = 'connected' | 'connecting' | 'disconnected';

export class MarketWebSocket {
  private ws: WebSocket | null = null;
  private symbol: string;
  private isDestroyed = false;
  private reconnectTimer: number | null = null;
  private onSnapshotCb: (data: WsSnapshotPayload) => void;
  private onStatusCb: (status: WsStatus) => void;

  constructor(
    symbol: string,
    onSnapshot: (data: WsSnapshotPayload) => void,
    onStatus: (status: WsStatus) => void
  ) {
    this.symbol = symbol;
    this.onSnapshotCb = onSnapshot;
    this.onStatusCb = onStatus;
    this.connect();
  }

  public setSymbol(newSymbol: string) {
    if (this.symbol === newSymbol) return;
    this.symbol = newSymbol;
    this.reconnect();
  }

  private connect() {
    if (this.isDestroyed) return;

    this.onStatusCb('connecting');

    const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    const host = window.location.host;
    const url = `${protocol}//${host}/api/v1/ws/${encodeURIComponent(this.symbol)}`;

    try {
      this.ws = new WebSocket(url);

      this.ws.onopen = () => {
        this.onStatusCb('connected');
      };

      this.ws.onmessage = (event) => {
        try {
          const data: WsSnapshotPayload = JSON.parse(event.data);
          this.onSnapshotCb(data);
        } catch (err) {
          console.error('Failed to parse WebSocket message:', err);
        }
      };

      this.ws.onclose = () => {
        if (!this.isDestroyed) {
          this.onStatusCb('disconnected');
          this.scheduleReconnect();
        }
      };

      this.ws.onerror = () => {
        if (this.ws) {
          this.ws.close();
        }
      };
    } catch (err) {
      console.error('WebSocket connection error:', err);
      this.scheduleReconnect();
    }
  }

  private scheduleReconnect() {
    if (this.reconnectTimer) {
      window.clearTimeout(this.reconnectTimer);
    }
    this.reconnectTimer = window.setTimeout(() => {
      this.connect();
    }, 1500);
  }

  public reconnect() {
    if (this.ws) {
      this.ws.close();
    }
    this.connect();
  }

  public destroy() {
    this.isDestroyed = true;
    if (this.reconnectTimer) {
      window.clearTimeout(this.reconnectTimer);
    }
    if (this.ws) {
      this.ws.close();
      this.ws = null;
    }
  }
}

export class UserWebSocket {
  private ws: WebSocket | null = null;
  private apiKey: string;
  private isDestroyed = false;
  private reconnectTimer: number | null = null;
  private onSnapshotCb: (data: WsUserSnapshotPayload) => void;

  constructor(
    apiKey: string,
    onSnapshot: (data: WsUserSnapshotPayload) => void
  ) {
    this.apiKey = apiKey;
    this.onSnapshotCb = onSnapshot;
    this.connect();
  }

  public setApiKey(apiKey: string) {
    if (this.apiKey === apiKey) return;
    this.apiKey = apiKey;
    this.reconnect();
  }

  private connect() {
    if (this.isDestroyed || !this.apiKey) return;

    const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    const host = window.location.host;
    const url = `${protocol}//${host}/api/v1/ws/user/${encodeURIComponent(this.apiKey)}`;

    try {
      this.ws = new WebSocket(url);

      this.ws.onmessage = (event) => {
        try {
          const data: WsUserSnapshotPayload = JSON.parse(event.data);
          this.onSnapshotCb(data);
        } catch (err) {
          console.error('Failed to parse User WebSocket message:', err);
        }
      };

      this.ws.onclose = () => {
        if (!this.isDestroyed) {
          this.scheduleReconnect();
        }
      };

      this.ws.onerror = () => {
        if (this.ws) {
          this.ws.close();
        }
      };
    } catch (err) {
      console.error('User WebSocket connection error:', err);
      this.scheduleReconnect();
    }
  }

  private scheduleReconnect() {
    if (this.reconnectTimer) {
      window.clearTimeout(this.reconnectTimer);
    }
    this.reconnectTimer = window.setTimeout(() => {
      this.connect();
    }, 1500);
  }

  public reconnect() {
    if (this.ws) {
      this.ws.close();
    }
    this.connect();
  }

  public destroy() {
    this.isDestroyed = true;
    if (this.reconnectTimer) {
      window.clearTimeout(this.reconnectTimer);
    }
    if (this.ws) {
      this.ws.close();
      this.ws = null;
    }
  }
}


// One shared WebSocket to the gateway hub (/ws): authenticates with the first frame (the token never goes into
// the URL), re-authenticates when the access token rotates, subscribes to the channels components need and
// reconnects with exponential backoff.

import { tokens } from "@/api/client";
import type { WsChannel, WsEvent } from "@/api/types";

type Handler = (event: WsEvent) => void;
export type SocketState = "idle" | "connecting" | "open" | "closed";

export class SocketManager {
  private ws: WebSocket | null = null;
  private handlers = new Map<WsChannel, Set<Handler>>();
  private stateListeners = new Set<(state: SocketState) => void>();
  private retry = 0;
  private timer: ReturnType<typeof setTimeout> | null = null;
  private stopped = true;
  state: SocketState = "idle";

  constructor(
    private readonly url: () => string,
    private readonly factory: (url: string) => WebSocket = (u) => new WebSocket(u),
  ) {
    tokens.subscribe((token) => {
      if (token && this.ws?.readyState === WebSocket.OPEN) this.send({ type: "auth", token });
      if (!token) this.stop();
    });
  }

  private setState(state: SocketState): void {
    this.state = state;
    this.stateListeners.forEach((l) => l(state));
  }

  onState(listener: (state: SocketState) => void): () => void {
    this.stateListeners.add(listener);
    return () => this.stateListeners.delete(listener);
  }

  private send(message: Record<string, unknown>): void {
    if (this.ws?.readyState === WebSocket.OPEN) this.ws.send(JSON.stringify(message));
  }

  private channels(): WsChannel[] {
    return [...this.handlers.entries()].filter(([, set]) => set.size > 0).map(([channel]) => channel);
  }

  start(): void {
    this.stopped = false;
    if (!this.ws) this.connect();
  }

  stop(): void {
    this.stopped = true;
    if (this.timer) clearTimeout(this.timer);
    this.ws?.close();
    this.ws = null;
    this.setState("closed");
  }

  private connect(): void {
    const token = tokens.accessToken;
    if (this.stopped || !token) return;
    this.setState("connecting");
    const ws = this.factory(this.url());
    this.ws = ws;
    ws.onopen = () => {
      ws.send(JSON.stringify({ type: "auth", token: tokens.accessToken }));
    };
    ws.onmessage = (message) => {
      const frame = JSON.parse(String(message.data)) as Record<string, unknown>;
      if (frame.type === "welcome") {
        this.retry = 0;
        this.setState("open");
        const channels = this.channels();
        if (channels.length) this.send({ type: "subscribe", channels });
      } else if (frame.type === "ping") {
        this.send({ type: "pong" });
      } else if (typeof frame.channel === "string" && typeof frame.event_type === "string") {
        const event = frame as unknown as WsEvent;
        this.handlers.get(event.channel)?.forEach((h) => h(event));
      }
    };
    ws.onclose = () => {
      if (this.ws !== ws) return;
      this.ws = null;
      this.setState("closed");
      if (this.stopped) return;
      const delay = Math.min(30_000, 1000 * 2 ** this.retry) * (0.75 + Math.random() * 0.5);
      this.retry += 1;
      this.timer = setTimeout(() => this.connect(), delay);
    };
  }

  subscribe(channel: WsChannel, handler: Handler): () => void {
    let set = this.handlers.get(channel);
    if (!set) {
      set = new Set();
      this.handlers.set(channel, set);
    }
    const first = set.size === 0;
    set.add(handler);
    if (first) this.send({ type: "subscribe", channels: [channel] });
    return () => {
      set.delete(handler);
      if (set.size === 0) this.send({ type: "unsubscribe", channels: [channel] });
    };
  }
}

export const socket = new SocketManager(() => {
  const scheme = window.location.protocol === "https:" ? "wss" : "ws";
  return `${scheme}://${window.location.host}/ws`;
});

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { tokens } from "@/api/client";
import { SocketManager } from "@/hooks/socket";

class FakeSocket {
  static OPEN = 1;
  readyState = 0;
  sent: Record<string, unknown>[] = [];
  onopen: (() => void) | null = null;
  onmessage: ((m: { data: string }) => void) | null = null;
  onclose: (() => void) | null = null;
  constructor(public url: string) {}
  send(data: string) {
    this.sent.push(JSON.parse(data));
  }
  close() {
    this.readyState = 3;
    this.onclose?.();
  }
  open() {
    this.readyState = 1;
    this.onopen?.();
  }
  receive(frame: Record<string, unknown>) {
    this.onmessage?.({ data: JSON.stringify(frame) });
  }
}

describe("SocketManager", () => {
  let sockets: FakeSocket[];
  let manager: SocketManager;

  beforeEach(() => {
    vi.stubGlobal("WebSocket", FakeSocket);
    sockets = [];
    tokens.set({ access_token: "access-1", refresh_token: "refresh-xxxxxxxxxxxxxxxxxxxxxx" });
    manager = new SocketManager(() => "ws://test/ws", (url) => {
      const s = new FakeSocket(url);
      sockets.push(s);
      return s as unknown as WebSocket;
    });
  });
  afterEach(() => {
    manager.stop();
    tokens.clear();
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it("authenticates with the first frame, subscribes after welcome and dispatches events", () => {
    const handler = vi.fn();
    manager.subscribe("incidents", handler);
    manager.start();
    const ws = sockets[0]!;
    expect(ws.url).toBe("ws://test/ws"); // no token in the URL
    ws.open();
    expect(ws.sent[0]).toEqual({ type: "auth", token: "access-1" });
    ws.receive({ type: "welcome" });
    expect(manager.state).toBe("open");
    expect(ws.sent[1]).toEqual({ type: "subscribe", channels: ["incidents"] });

    ws.receive({ channel: "incidents", event_type: "incident.created", data: { number: 1 } });
    ws.receive({ channel: "logs", event_type: "log.ingested", data: {} });
    expect(handler).toHaveBeenCalledOnce();
    expect(handler.mock.calls[0]![0]).toMatchObject({ event_type: "incident.created", data: { number: 1 } });

    ws.receive({ type: "ping", ts: 1 });
    expect(ws.sent.at(-1)).toEqual({ type: "pong" });
  });

  it("subscribes and unsubscribes channels while connected and re-authenticates on token rotation", () => {
    manager.start();
    const ws = sockets[0]!;
    ws.open();
    ws.receive({ type: "welcome" });
    const off = manager.subscribe("logs", () => undefined);
    expect(ws.sent.at(-1)).toEqual({ type: "subscribe", channels: ["logs"] });
    off();
    expect(ws.sent.at(-1)).toEqual({ type: "unsubscribe", channels: ["logs"] });
    tokens.set({ access_token: "access-2", refresh_token: "refresh-yyyyyyyyyyyyyyyyyyyyyy" });
    expect(ws.sent.at(-1)).toEqual({ type: "auth", token: "access-2" });
  });

  it("reconnects with backoff and stops on logout", () => {
    vi.useFakeTimers();
    manager.start();
    sockets[0]!.open();
    sockets[0]!.onclose?.();
    expect(manager.state).toBe("closed");
    vi.advanceTimersByTime(2000);
    expect(sockets).toHaveLength(2);
    tokens.clear();
    vi.advanceTimersByTime(60_000);
    expect(sockets).toHaveLength(2);
  });
});

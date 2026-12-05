import { type QueryKey, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";

import type { WsChannel, WsEvent } from "@/api/types";

import { socket, type SocketState } from "./socket";

/** Run a handler for every event on a channel while the component is mounted. */
export function useChannel(channel: WsChannel, handler: (event: WsEvent) => void): void {
  const ref = useRef(handler);
  ref.current = handler;
  useEffect(() => socket.subscribe(channel, (event) => ref.current(event)), [channel]);
}

/** Invalidate queries (by key prefix) when events arrive on the given channels; bursts are coalesced. */
export function useLiveInvalidate(channels: WsChannel[], keys: QueryKey[]): void {
  const queryClient = useQueryClient();
  const pending = useRef<ReturnType<typeof setTimeout> | null>(null);
  const keysRef = useRef(keys);
  keysRef.current = keys;
  const channelKey = channels.join(",");
  useEffect(() => {
    const flush = () => {
      pending.current = null;
      keysRef.current.forEach((queryKey) => void queryClient.invalidateQueries({ queryKey }));
    };
    const unsubscribers = channelKey.split(",").map((c) =>
      socket.subscribe(c as WsChannel, () => {
        if (!pending.current) pending.current = setTimeout(flush, 750);
      }),
    );
    return () => {
      unsubscribers.forEach((u) => u());
      if (pending.current) clearTimeout(pending.current);
    };
  }, [channelKey, queryClient]);
}

export function useSocketState(): SocketState {
  const [state, setState] = useState<SocketState>(socket.state);
  useEffect(() => socket.onState(setState), []);
  return state;
}

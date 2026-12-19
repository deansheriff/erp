/**
 * Chat (Phase 14f, ADR 0036). One WebSocket to `/ws/chat` for the whole app, signed in
 * with the device token. The server only sends small notices ("a message in
 * conversation X", "something changed", "read"), never message text; screens fetch what
 * they show through the API. The socket reconnects after a drop, waiting longer each time.
 */

import { createContext, useCallback, useContext, useEffect, useRef, useState } from 'react';
import { AppState } from 'react-native';

import { useSession } from './session';

export type Notice = { type: 'message' | 'changed' | 'read' | string; conversation?: string; message?: string };

export type Segment = { text: string; mention: boolean; me: boolean };
export type Reaction = { emoji: string; count: number; mine: boolean; names: string[] };
export type ChatMessage = {
  id: string;
  sender: string;
  sender_id: string | null;
  mine: boolean;
  body: string;
  segments: Segment[];
  created_at: string;
  edited: boolean;
  deleted: boolean;
  attachments: { url: string; name: string; size_bytes: number }[];
  reactions: Reaction[];
  pinned_by: string | null;
  can_edit: boolean;
  can_delete: boolean;
  mentions_me: boolean;
  /** Under an AI agent's message (ADR 0041 18d): what it's about, with links. */
  card?: { title?: string; text?: string; tone?: 'success' | 'warning' | 'danger' | 'info' | 'neutral'; links?: { label: string; href: string }[] } | null; // as the server sends it (agents/talk.py)
};
export type Receipt = { names: string[]; count: number; of: number; show_names: boolean; mine: boolean };
export type MessagePage = { messages: ChatMessage[]; more_before: boolean; read_only: boolean; receipt: Receipt | null };
export type Conversation = {
  id: string;
  kind: 'direct' | 'group' | 'channel';
  title: string;
  unread: number;
  preview: string | null;
  last_at: string | null;
  read_only: boolean;
};

type Listener = (notice: Notice) => void;
type ChatSocket = { subscribe: (listener: Listener) => () => void; connected: boolean };

const ChatContext = createContext<ChatSocket | null>(null);

export function useChatSocket(): ChatSocket {
  const value = useContext(ChatContext);
  if (!value) throw new Error('useChatSocket outside ChatProvider');
  return value;
}

/** Calls `handler` for every notice while the screen is mounted. */
export function useChatNotices(handler: Listener): void {
  const { subscribe } = useChatSocket();
  const latest = useRef(handler);
  latest.current = handler;
  useEffect(() => subscribe((n) => latest.current(n)), [subscribe]);
}

/** The socket's address for an `https://` (or local `http://`) server. */
export function socketUrl(server: string): string {
  return `${server.replace(/^http/, 'ws')}/ws/chat`;
}

const UNAUTHORISED = 4401;
const MAX_WAIT_MS = 60_000;

export function ChatProvider({ children }: { children: React.ReactNode }) {
  const { server, token, stage, locked } = useSession();
  const listeners = useRef(new Set<Listener>());
  const [connected, setConnected] = useState(false);
  const active = stage === 'signed-in' && !locked && !!server && !!token;

  useEffect(() => {
    if (!active || !server || !token) return;
    let socket: WebSocket | null = null;
    let wait = 1_000;
    let timer: ReturnType<typeof setTimeout> | null = null;
    let stopped = false;

    const open = () => {
      if (stopped) return;
      const Socket = WebSocket as unknown as new (
        url: string,
        protocols?: string | string[] | null,
        options?: { headers: Record<string, string> },
      ) => WebSocket;
      socket = new Socket(socketUrl(server), null, { headers: { Authorization: `Bearer ${token}` } });
      socket.onopen = () => {
        wait = 1_000;
        setConnected(true);
      };
      socket.onmessage = (event) => {
        try {
          const notice = JSON.parse(String(event.data)) as Notice;
          listeners.current.forEach((l) => l(notice));
        } catch {
          // Not a notice: ignore it.
        }
      };
      socket.onclose = (event) => {
        setConnected(false);
        socket = null;
        if (stopped || event.code === UNAUTHORISED) return; // signed out elsewhere: the next API call says so
        timer = setTimeout(open, wait);
        wait = Math.min(wait * 2, MAX_WAIT_MS);
      };
    };

    open();
    // Coming back to the app: reconnect straight away rather than waiting out the delay.
    const appState = AppState.addEventListener('change', (state) => {
      if (state === 'active' && !socket) {
        if (timer) clearTimeout(timer);
        wait = 1_000;
        open();
      }
    });
    return () => {
      stopped = true;
      appState.remove();
      if (timer) clearTimeout(timer);
      socket?.close();
    };
  }, [active, server, token]);

  const subscribe = useCallback((listener: Listener) => {
    listeners.current.add(listener);
    return () => {
      listeners.current.delete(listener);
    };
  }, []);

  return <ChatContext.Provider value={{ subscribe, connected }}>{children}</ChatContext.Provider>;
}

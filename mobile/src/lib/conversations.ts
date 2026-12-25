/** Customer conversations (ADR 0042, 19e): what `/api/v1/conversations` returns, and the
 * pieces of the screens that don't draw anything. Everything goes through the ERP, which
 * talks to Chatwoot; the phone never does. */

import { OfflineError } from './api';

export type Channel = 'whatsapp' | 'instagram' | 'facebook' | 'website' | 'other' | string;
export type Tab = 'open' | 'pending' | 'resolved';

export type CustomerChat = {
  id: string;
  name: string;
  initials: string;
  channel: Channel;
  channel_label: string;
  preview: string;
  when: string;
  unread: boolean;
  branch: string | null;
  assignee: string | null;
  mine: boolean;
  status: string;
};
export type ChatList = {
  chats: CustomerChat[];
  counts: { open: number; pending: number };
  more: boolean;
  branches: { id: string; name: string }[];
  channels: { key: string; label: string }[];
  set_up: boolean;
};
export type ChatFile = { url: string; type: string; name: string };
export type Bubble = {
  id: string;
  kind: 'incoming' | 'outgoing' | 'note' | 'activity';
  sender: string;
  content: string;
  time: string;
  /** Shown above the first message of a day. */
  day: string | null;
  failed: boolean;
  files: ChatFile[];
};
export type ReplyBox = {
  may_reply: boolean;
  has_token: boolean;
  sender: string;
  window_closed: boolean;
  bot_answering: boolean;
  /** Marking it pending gives it back to the bot. */
  bot_inbox: boolean;
  resolved: boolean;
  max_length: number;
  assignee_id: string | null;
  people: { id: string; name: string; me: boolean }[];
};
export type OpenChat = {
  changed: true;
  version: string;
  id: string;
  name: string;
  channel: Channel;
  channel_label: string;
  status: 'open' | 'pending' | 'snoozed' | 'resolved';
  status_label: string;
  branch: string | null;
  assignee: string | null;
  messages: Bubble[];
  earlier: boolean;
  /** The message went, but taking the chat over didn't. */
  warning: string | null;
  reply: ReplyBox;
};
export type ChatPoll = OpenChat | { changed: false; version: string };

export type Piece = { text: string; field: string | null };
export type Template = {
  id: string;
  title: string;
  category: string;
  language: string;
  body: string;
  header: Piece[];
  pieces: Piece[];
  footer: string;
  buttons: string[];
  blanks: { field: string; label: string; example: string; around: string }[];
};

export type Line = { number: string; total: string; detail: string; tone: string; status: string };
export type Choice = { id: string; name: string; code: string; why: string };
export type CustomerPanel = {
  name: string;
  initials: string;
  phone: string | null;
  email: string | null;
  channel: Channel;
  channel_label: string;
  first_contact: string | null;
  last_branch: string | null;
  linked: { name: string; code: string; how: string } | null;
  may_link: boolean;
  suggestions: Choice[];
  caution: string;
  orders: Line[];
  /** Null: this person may not see invoices. */
  invoices: Line[] | null;
  owes: string | null;
  memory: { facts: string[]; chats: string[] } | null;
};

/** Sending waits longer than other calls: a file goes up to the server, then to Chatwoot. */
export const SEND_TIMEOUT_MS = 120_000;
export const POLL_MS = 5_000;
export const LIST_POLL_MS = 20_000;
export const MAX_FILE_BYTES = 15 * 1024 * 1024;

/** The kinds the server takes (conversations/replies.py FILE_TYPES), for the file picker. */
export const FILE_TYPES = [
  'image/png',
  'image/jpeg',
  'image/webp',
  'application/pdf',
  'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
  'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
  'audio/mpeg',
  'audio/ogg',
  'video/mp4',
];

/** No answer after sending doesn't mean it wasn't sent: say so, or staff send it twice. */
export function sendProblem(error: unknown): string | null {
  if (!(error instanceof OfflineError)) return null;
  return "We couldn't tell if that was sent. Check the chat before you send it again.";
}

/** A blank as the server tidies it (conversations/whatsapp.py), so the preview is what the
 * customer gets. */
export function tidy(value: string): string {
  return value
    .replace(/\s+/g, ' ')
    .replace(/(^|[\s(])"/g, '$1\u201C')
    .replace(/"/g, '\u201D')
    .replace(/'/g, '\u2019')
    .replace(/[<>]/g, '')
    .trim();
}

/** The finished text, with each empty blank as "[Blank 2]". */
export function preview(pieces: Piece[], values: Record<string, string>, blanks: Template['blanks']): string {
  return pieces
    .map((p) => {
      if (!p.field) return p.text;
      const label = blanks.find((b) => b.field === p.field)?.label ?? p.text;
      return tidy(values[p.field] ?? '') || `[${label}]`;
    })
    .join('');
}

/** A template in the list, with its blanks as dots rather than {{1}}. */
export function outline(template: Template): string {
  return template.pieces
    .map((p) => (p.field ? '…' : p.text))
    .join('')
    .replace(/\s+/g, ' ')
    .trim();
}

export type ListFilters = { tab: Tab; q: string; branch: string; channel: string; assigned: 'anyone' | 'me' | 'unassigned' };

export function listPath(f: ListFilters, page = 1): string {
  const given: [string, string][] = [
    ['tab', f.tab],
    ['q', f.q.trim()],
    ['branch', f.branch],
    ['channel', f.channel],
    ['assigned', f.assigned === 'anyone' ? '' : f.assigned],
    ['page', page > 1 ? String(page) : ''],
  ];
  const query = given.filter(([, v]) => v).map(([k, v]) => `${k}=${encodeURIComponent(v)}`);
  return `/conversations?${query.join('&')}`;
}

/** A photo's name for sending. The picker re-saves photos as JPEG but can keep the old
 * name ("IMG_1.HEIC"), and the server goes by what the name says. */
export function photoName(name: string | null | undefined, type: string): string {
  const ending = type === 'image/png' ? 'png' : type === 'image/webp' ? 'webp' : 'jpg';
  const stem = (name ?? '').replace(/\.[^.]*$/, '').trim() || 'photo';
  return `${stem}.${ending}`;
}

/** The number on the Chat tab: team chats with something unread, plus customers waiting. */
export function tabCount(unread: number, waiting: number): string | undefined {
  const total = unread + waiting;
  if (!total) return undefined;
  return total > 99 ? '99+' : String(total);
}

/** The newest first, for a list that starts at the bottom. */
export function newestFirst(messages: Bubble[]): Bubble[] {
  return [...messages].reverse();
}

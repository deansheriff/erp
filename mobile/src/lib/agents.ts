/** Agents' tasks in the app (ADR 0041, 18g): the shapes `/api/v1/agents` returns, and
 * where a web link from a task leads. */

import type { Tone } from './theme';

export type TaskRow = {
  id: string;
  number: string;
  agent: string;
  request: string;
  status: 'queued' | 'working' | 'waiting' | 'done' | 'failed' | 'cancelled';
  waiting_for: 'question' | 'steps' | 'drafts' | null;
  badge: { label: string; tone: Tone };
  created_at: string;
  updated_at: string;
};

export type AgentChoice = { id: string; name: string; job: string; areas: string[] };

export type TaskList = {
  tab: string;
  tabs: { key: string; label: string; count: number }[];
  tasks: TaskRow[];
  agents: AgentChoice[];
  problem: string | null;
  tasks_left: number;
  task_cap: number;
  max_files: number;
  file_days: number;
};

export type TaskEvent = {
  id: string;
  kind: 'request' | 'message' | 'question' | 'answer' | 'lookup' | 'result' | 'note' | 'error';
  text: string;
  created_at: string;
  drafted: boolean;
  open?: boolean;
  links: { label: string; url: string }[];
  files: { id: string; name: string; size: number | null; state: string; tone: Tone }[];
};

export type DraftField = {
  name: string;
  label: string;
  kind: string; // text, email, date, number, textarea, select, attachment
  required: boolean;
  blank: boolean; // left for the person: the agent never sees it
  hint: string;
  value: string;
  shown: string;
  options: { value: string; label: string }[];
  suggested: boolean;
};

export type Draft = {
  id: string;
  position: number;
  noun: string;
  title: string;
  status: 'pending' | 'confirmed' | 'discarded' | 'expired';
  note: string | null;
  error: string | null;
  link: string | null;
  expires_in: number | null;
  fields: DraftField[];
  lines: { name: string; label: string; columns: { name: string; label: string }[]; rows: Record<string, string>[] }[];
};

export type Reply = {
  position: number;
  recipient: string;
  language: string;
  body: string;
  figures: { label: string; value: string; link: string | null }[];
  note: string | null;
};

export type Task = {
  task: TaskRow & {
    error: string | null;
    working: boolean;
    checking_files: boolean;
    can_cancel: boolean;
    carry_on: boolean;
    composer: 'answer' | 'more' | null;
    web_url: string;
  };
  agent: { name: string; job: string; areas: string[] };
  tasks_left: number;
  events: TaskEvent[];
  drafts: Draft[];
  pending: number;
  replies: Reply[];
  confirmed?: number;
  stopped_at?: string | null;
  problem?: string | null;
};

/** A task's page in the app, from a web link to it; null for any other link. */
export function taskPathFor(url: string | null | undefined): string | null {
  if (!url) return null;
  const match = /^\/agents\/tasks\/([0-9a-f-]{36})$/.exec(url.split(/[?#]/)[0]);
  return match ? `/tasks/${match[1]}` : null;
}

export const DRAFT_STATUS: Record<Draft['status'], [Tone, string]> = {
  pending: ['warning', 'To confirm'],
  confirmed: ['success', 'Confirmed'],
  discarded: ['neutral', 'Discarded'],
  expired: ['neutral', 'Expired'],
};

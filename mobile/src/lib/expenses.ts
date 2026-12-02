/** The expense shapes the API returns (Phase 14e). */

import type { Tone } from './theme';

export type ExpenseDoc = {
  id: string;
  number: string;
  kind: 'claim' | 'advance';
  title: string;
  total: string;
  status: string;
  current_step: string | null;
  created_at: string;
  submitted_at: string | null;
  paid_at: string | null;
  paid_amount: string | null;
  outstanding: string | null;
  can_cancel: boolean;
  person?: string;
  flags?: string[];
  lines?: {
    id: string;
    date: string;
    category: string;
    description: string;
    amount: string;
    original_amount: string | null;
    receipt_url: string | null;
    receipt_name: string | null;
    no_receipt_reason: string | null;
  }[];
  steps?: { kind: string; approver: string | null; status: string; decided_by: string | null; decided_at: string | null; note: string | null }[];
};

/** The web's words for a document's status. */
export const STATUS: Record<string, [Tone, string]> = {
  draft: ['neutral', 'Draft'],
  submitted: ['warning', 'Waiting for approval'],
  returned: ['info', 'Sent back to you'],
  approved: ['success', 'Approved'],
  rejected: ['danger', 'Rejected'],
  reimbursed: ['success', 'Paid'],
  cancelled: ['neutral', 'Cancelled'],
};

export function statusOf(status: string): [Tone, string] {
  return STATUS[status] ?? ['neutral', status];
}

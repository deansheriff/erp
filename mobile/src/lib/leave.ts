/** The leave shapes the API returns (Phase 14e). */

import type { Tone } from './theme';

export type LeaveRequest = {
  id: string;
  type: string;
  type_id: string;
  start: string;
  end: string;
  start_half: boolean;
  end_half: boolean;
  days: string;
  reason: string | null;
  status: 'pending' | 'approved' | 'rejected' | 'cancelled';
  step: string;
  manager: string | null;
  certificate_needed: boolean;
  waiting_for_certificate: boolean;
  created_at: string;
  decisions: { step: string; decision: string; by: string | null; at: string; note: string | null }[];
  can_cancel: boolean;
};

export type Balance = {
  type_id: string;
  type: string;
  has_balance: boolean;
  entitlement: string;
  carried_over: string;
  adjustments: string;
  taken: string;
  pending: string;
  available: string;
};

export type LeaveType = {
  id: string;
  name: string;
  paid: boolean;
  counting: string;
  has_balance: boolean;
  certificate_after_days: string | null;
};

export type MyLeave = {
  year: number;
  balances: Balance[];
  types: LeaveType[];
  manager: string | null;
  upcoming: LeaveRequest[];
  history: LeaveRequest[];
};

export const STATUS: Record<LeaveRequest['status'], [Tone, string]> = {
  pending: ['warning', 'Waiting for approval'],
  approved: ['success', 'Approved'],
  rejected: ['danger', 'Rejected'],
  cancelled: ['neutral', 'Cancelled'],
};

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

/** "8 – 12 Dec 2026", "8 Dec 2026", "28 Nov – 2 Dec 2026". */
export function dateSpan(start: string, end: string): string {
  const [ys, ms, ds] = start.split('-').map(Number);
  const [ye, me, de] = end.split('-').map(Number);
  if (start === end) return `${ds} ${MONTHS[ms - 1]} ${ys}`;
  if (ys === ye && ms === me) return `${ds} – ${de} ${MONTHS[me - 1]} ${ye}`;
  if (ys === ye) return `${ds} ${MONTHS[ms - 1]} – ${de} ${MONTHS[me - 1]} ${ye}`;
  return `${ds} ${MONTHS[ms - 1]} ${ys} – ${de} ${MONTHS[me - 1]} ${ye}`;
}

/** "5 days", "1 day", "4.5 days". */
export function dayCount(days: string): string {
  const n = Number(days);
  return `${days} ${n === 1 ? 'day' : 'days'}`;
}

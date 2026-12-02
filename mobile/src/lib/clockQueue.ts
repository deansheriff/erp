/**
 * Clock-ins and clock-outs made without signal (ADR 0036). Each is kept on the phone with
 * the phone's time and an id the phone chooses, and sent in order once the phone is back
 * online. The server accepts it if offline clock-in is switched on and it arrives within
 * the admin's limit; a resend with the same id is recognised, so nothing is counted twice.
 */

import { ApiError, OfflineError } from './api';

export type QueuedPhoto = { uri: string; name: string; type: string };

export type ClockEvent = {
  id: string;
  action: 'in' | 'out';
  /** ISO 8601 with its offset, from the phone's clock. */
  recordedAt: string;
  latitude?: number;
  longitude?: number;
  accuracy?: number;
  photo?: QueuedPhoto;
};

export type Rejected = { event: ClockEvent; message: string };

export type FlushResult = {
  /** Still waiting: the server couldn't be reached (or had a problem of its own). */
  remaining: ClockEvent[];
  sent: ClockEvent[];
  /** Refused by the server (switched off, too late, outside the geofence...). */
  rejected: Rejected[];
};

/** Whether an error from sending means "try again later" rather than "refused". */
export function shouldRetry(error: unknown): boolean {
  if (error instanceof OfflineError) return true;
  if (error instanceof ApiError) return error.status >= 500 || error.status === 429;
  return true;
}

/**
 * Sends queued events oldest first. Stops at the first one that can't be delivered yet,
 * so a clock-out never overtakes its clock-in. A refused event is dropped and reported.
 */
export async function flushQueue(
  queue: ClockEvent[],
  send: (event: ClockEvent) => Promise<void>,
): Promise<FlushResult> {
  const ordered = [...queue].sort((a, b) => a.recordedAt.localeCompare(b.recordedAt));
  const result: FlushResult = { remaining: [], sent: [], rejected: [] };
  for (let i = 0; i < ordered.length; i += 1) {
    const event = ordered[i];
    try {
      await send(event);
      result.sent.push(event);
    } catch (error) {
      if (shouldRetry(error)) {
        result.remaining = ordered.slice(i);
        return result;
      }
      const message = error instanceof ApiError ? error.message : 'It was refused.';
      result.rejected.push({ event, message });
    }
  }
  return result;
}

/** The fields the server's `/attendance/clock` endpoint takes for an event. */
export function clockFields(event: ClockEvent, offline: boolean): Record<string, string> {
  const fields: Record<string, string> = { action: event.action };
  if (event.latitude !== undefined && event.longitude !== undefined) {
    fields.latitude = event.latitude.toFixed(6);
    fields.longitude = event.longitude.toFixed(6);
    if (event.accuracy !== undefined) fields.accuracy = String(Math.round(event.accuracy));
  }
  if (offline) {
    fields.recorded_at = event.recordedAt;
    fields.event_id = event.id;
  }
  return fields;
}

/** Whether the person is clocked in, as far as the phone knows: the server's answer, then
 * whatever is still waiting to be sent. */
export function clockedInAfter(serverSays: boolean, queue: ClockEvent[]): boolean {
  const last = [...queue].sort((a, b) => a.recordedAt.localeCompare(b.recordedAt)).at(-1);
  return last ? last.action === 'in' : serverSays;
}

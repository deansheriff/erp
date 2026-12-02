import { describe, expect, it } from '@jest/globals';

import { ApiError, OfflineError } from './api';
import { clockedInAfter, clockFields, flushQueue, type ClockEvent } from './clockQueue';

const event = (id: string, action: 'in' | 'out', recordedAt: string): ClockEvent => ({
  id,
  action,
  recordedAt,
});

const IN = event('a', 'in', '2026-12-02T07:55:00.000Z');
const OUT = event('b', 'out', '2026-12-02T17:05:00.000Z');

describe('flushQueue', () => {
  it('sends oldest first', async () => {
    const sent: string[] = [];
    const result = await flushQueue([OUT, IN], async (e) => {
      sent.push(e.id);
    });
    expect(sent).toEqual(['a', 'b']);
    expect(result.remaining).toEqual([]);
    expect(result.rejected).toEqual([]);
  });

  it('keeps the rest when the phone is still offline, so a clock-out never overtakes', async () => {
    const result = await flushQueue([IN, OUT], async () => {
      throw new OfflineError();
    });
    expect(result.remaining.map((e) => e.id)).toEqual(['a', 'b']);
    expect(result.sent).toEqual([]);
  });

  it('drops and reports what the server refuses, and carries on', async () => {
    const result = await flushQueue([IN, OUT], async (e) => {
      if (e.id === 'a') {
        throw new ApiError(409, 'conflict', 'Offline clock-in is switched off.');
      }
    });
    expect(result.rejected).toEqual([{ event: IN, message: 'Offline clock-in is switched off.' }]);
    expect(result.sent.map((e) => e.id)).toEqual(['b']);
  });

  it('retries later when the server has a problem of its own', async () => {
    const result = await flushQueue([IN], async () => {
      throw new ApiError(503, 'http_error', 'Service Unavailable');
    });
    expect(result.remaining).toEqual([IN]);
  });
});

describe('clockFields', () => {
  it('sends the time and id only for an offline event', () => {
    const located = { ...IN, latitude: 6.4281, longitude: 3.4219, accuracy: 12.4 };
    expect(clockFields(located, false)).toEqual({
      action: 'in',
      latitude: '6.428100',
      longitude: '3.421900',
      accuracy: '12',
    });
    expect(clockFields(IN, true)).toEqual({
      action: 'in',
      recorded_at: '2026-12-02T07:55:00.000Z',
      event_id: 'a',
    });
  });
});

describe('clockedInAfter', () => {
  it('follows the newest waiting event, else the server', () => {
    expect(clockedInAfter(false, [])).toBe(false);
    expect(clockedInAfter(false, [IN])).toBe(true);
    expect(clockedInAfter(true, [IN, OUT])).toBe(false);
  });
});

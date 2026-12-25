import { describe, expect, it } from '@jest/globals';

import { ago, distance, firstName, fullDate, initials, minutes, orgInitials, shortDay } from './format';

describe('format', () => {
  it('writes durations as the web does', () => {
    expect(minutes(0)).toBe('0m');
    expect(minutes(45)).toBe('45m');
    expect(minutes(60)).toBe('1h');
    expect(minutes(490)).toBe('8h 10m');
  });

  it('writes days and distances', () => {
    expect(shortDay('2026-12-01')).toBe('Tue 1 Dec');
    expect(fullDate('2026-10-12')).toBe('12 Oct 2026');
    expect(fullDate(null)).toBe('—');
    expect(distance(22)).toBe('22 m');
    expect(distance(1500)).toBe('1.5 km');
    expect(distance(null)).toBeNull();
  });

  it('says how long ago', () => {
    const now = new Date('2026-12-02T10:00:00Z');
    expect(ago('2026-12-02T09:59:40Z', now)).toBe('just now');
    expect(ago('2026-12-02T09:55:00Z', now)).toBe('5 min ago');
    expect(ago('2026-12-02T07:00:00Z', now)).toBe('3 h ago');
  });

  it('shortens names', () => {
    expect(initials('Amaka Okafor')).toBe('AO');
    expect(initials('Chinedu Emeka Eze')).toBe('CE');
    expect(firstName('Amaka Okafor')).toBe('Amaka');
    expect(orgInitials('Adeyemi Holdings Ltd')).toBe('AH');
    expect(orgInitials(null)).toBe('K');
  });
});

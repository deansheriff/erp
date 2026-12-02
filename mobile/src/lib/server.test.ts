import { describe, expect, it } from '@jest/globals';

import { normaliseServer } from './server';

describe('normaliseServer', () => {
  it('assumes https and keeps only the origin', () => {
    expect(normaliseServer('erp.sherpackage.com')).toBe('https://erp.sherpackage.com');
    expect(normaliseServer(' https://ERP.sherpackage.com/login?next=/ ')).toBe(
      'https://erp.sherpackage.com',
    );
    expect(normaliseServer('erp.example.com:8443')).toBe('https://erp.example.com:8443');
  });

  it('allows plain http only for a local development address', () => {
    expect(normaliseServer('http://192.168.1.20:8000')).toBe('http://192.168.1.20:8000');
    expect(normaliseServer('http://localhost:8000')).toBe('http://localhost:8000');
    expect(normaliseServer('http://erp.example.com')).toBeNull();
  });

  it('refuses what is not an address', () => {
    expect(normaliseServer('')).toBeNull();
    expect(normaliseServer('my company')).toBeNull();
    expect(normaliseServer('intranet')).toBeNull();
  });
});

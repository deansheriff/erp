import { describe, expect, it, jest } from '@jest/globals';

jest.mock('expo-notifications', () => ({ setNotificationHandler: () => undefined }));

import { appPathFor } from './push';

describe('appPathFor', () => {
  it('opens what a notification is about', () => {
    expect(appPathFor('/leave/approvals?selected=1')).toBe('/approvals');
    expect(appPathFor('/expenses/approvals?selected=1')).toBe('/approvals');
    expect(appPathFor('/projects/approvals')).toBe('/approvals');
    expect(appPathFor('/attendance/team')).toBe('/approvals');
    expect(appPathFor('/leave')).toBe('/leave');
    expect(appPathFor('/expenses/0f8fad5b-d9cb-469f-a165-70867728950e')).toBe('/expenses/0f8fad5b-d9cb-469f-a165-70867728950e');
    expect(appPathFor('/announcements/abc?x=1')).toBe('/announcements/abc');
    expect(appPathFor('/attendance')).toBe('/attendance');
    expect(appPathFor('/chat/c/1')).toBe('/inbox');
    expect(appPathFor(null)).toBeNull();
  });
});

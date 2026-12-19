import { describe, expect, it } from '@jest/globals';

import { taskPathFor } from './agents';

describe('taskPathFor', () => {
  it('opens a task in the app, and anything else on the web', () => {
    expect(taskPathFor('/agents/tasks/0f8fad5b-d9cb-469f-a165-70867728950e')).toBe('/tasks/0f8fad5b-d9cb-469f-a165-70867728950e');
    expect(taskPathFor('/agents/tasks/0f8fad5b-d9cb-469f-a165-70867728950e?notice=all')).toBe('/tasks/0f8fad5b-d9cb-469f-a165-70867728950e');
    expect(taskPathFor('/finance/bills/0f8fad5b-d9cb-469f-a165-70867728950e')).toBeNull();
    expect(taskPathFor('/agents/tasks')).toBeNull();
  });
});

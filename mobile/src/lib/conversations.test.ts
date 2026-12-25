import { describe, expect, it } from '@jest/globals';

import { ApiError, OfflineError } from './api';
import { listPath, outline, photoName, preview, sendProblem, tabCount, tidy, type Template } from './conversations';

const template: Template = {
  id: 't',
  title: 'Item back in stock',
  category: 'Utility',
  language: 'English',
  body: 'Hello {{1}}, the {{2}} is back.',
  header: [],
  pieces: [
    { text: 'Hello ', field: null },
    { text: '1', field: 'body_1' },
    { text: ', the ', field: null },
    { text: '2', field: 'body_2' },
    { text: ' is back.', field: null },
  ],
  footer: '',
  buttons: [],
  blanks: [
    { field: 'body_1', label: 'Blank 1', example: 'Tunde', around: '' },
    { field: 'body_2', label: 'Blank 2', example: '', around: 'the ___ is back.' },
  ],
};

describe('templates', () => {
  it('tidies a blank as the server does', () => {
    expect(tidy('  Tunde\n  Bakare ')).toBe('Tunde Bakare');
    expect(tidy('the "big" one (\'new\') <b>')).toBe('the “big” one (’new’) b');
  });

  it('previews the finished message, naming what is still empty', () => {
    expect(preview(template.pieces, { body_1: ' Tunde ' }, template.blanks)).toBe('Hello Tunde, the [Blank 2] is back.');
    expect(preview(template.pieces, { body_1: 'Tunde', body_2: 'cooker' }, template.blanks)).toBe('Hello Tunde, the cooker is back.');
    expect(outline(template)).toBe('Hello …, the … is back.');
  });
});

describe('listPath', () => {
  it('sends only the filters in use', () => {
    const f = { tab: 'open', q: '', branch: '', channel: '', assigned: 'anyone' } as const;
    expect(listPath(f)).toBe('/conversations?tab=open');
    expect(listPath({ ...f, q: ' Amaka & Co ', assigned: 'me', channel: 'whatsapp' }, 2)).toBe(
      '/conversations?tab=open&q=Amaka%20%26%20Co&channel=whatsapp&assigned=me&page=2',
    );
  });
});

describe('sendProblem', () => {
  it('warns when a message may have gone', () => {
    expect(sendProblem(new OfflineError())).toMatch(/Check the chat/);
    expect(sendProblem(new ApiError(409, 'conflict', 'Refused'))).toBeNull();
  });
});

describe('photoName', () => {
  it('names a photo by what it is, not by what the phone called it', () => {
    expect(photoName('IMG_0042.HEIC', 'image/jpeg')).toBe('IMG_0042.jpg');
    expect(photoName(null, 'image/png')).toBe('photo.png');
    expect(photoName('', 'image/jpeg')).toBe('photo.jpg');
  });
});

describe('tabCount', () => {
  it('adds unread team chats and waiting customers', () => {
    expect(tabCount(0, 0)).toBeUndefined();
    expect(tabCount(3, 4)).toBe('7');
    expect(tabCount(60, 60)).toBe('99+');
  });
});

import test from 'node:test';
import assert from 'node:assert/strict';
import { picture, parseRequest } from '../../mods/image-pop/logic.js';

// fit() is tested with pasted's copy in pasted_logic.test.mjs.

test('picture takes a file name and a positive size, and drops the rest', () => {
  const p = { file: 'pasted-images/5-001.png', w: 300, h: 200 };
  assert.deepEqual(picture({ ...p, overlay: 'o1' }), p);
});

test('picture refuses props without a file or a positive size', () => {
  for (const bad of [null, undefined, {}, { overlay: 'o1' }, { file: 'a.png', w: 0, h: 5 },
    { file: 'a.png', w: 5 }, { file: 'a.png', w: '5', h: 5 }, { file: 5, w: 5, h: 5 }]) {
    assert.equal(picture(bad), null, JSON.stringify(bad));
  }
});

test('parseRequest takes a copy in popup-image/ with a positive size', () => {
  const r = { file: 'popup-image/1764620000123456789.png', w: 1600, h: 900 };
  assert.deepEqual(parseRequest(JSON.stringify({ ...r, extra: 1 })), r);
  for (const ext of ['gif', 'jpg']) {
    assert.equal(parseRequest(JSON.stringify({ ...r, file: `popup-image/5.${ext}` })).file, `popup-image/5.${ext}`);
  }
});

test('parseRequest refuses anything else', () => {
  const ok = { file: 'popup-image/5.png', w: 10, h: 10 };
  for (const bad of [null, '', '{', '[]', '"x"', 'null',
    JSON.stringify({ ...ok, file: '/etc/passwd' }),
    JSON.stringify({ ...ok, file: 'popup-image/../x.png' }),
    JSON.stringify({ ...ok, file: 'pasted-images/5-001.png' }),
    JSON.stringify({ ...ok, file: 'popup-image/5.svg' }),
    JSON.stringify({ ...ok, file: 'popup-image/5.png\n' }),
    JSON.stringify({ ...ok, w: 0 }),
    JSON.stringify({ ...ok, h: -1 }),
    JSON.stringify({ ...ok, w: '10' }),
    JSON.stringify({ file: ok.file })]) {
    assert.equal(parseRequest(bad), null, String(bad));
  }
});

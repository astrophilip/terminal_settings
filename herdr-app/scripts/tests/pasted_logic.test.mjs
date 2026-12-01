import test from 'node:test';
import assert from 'node:assert/strict';
import { parseEntries, parseCounts, toDrop, fit, sizes } from '../../mods/pasted/logic.js';
import * as logic from '../../mods/pasted/logic.js';
import * as pop from '../../mods/image-pop/logic.js';

const meta = (t, extra = {}) => {
  const id = extra.id ?? `${t}-001`;
  return { id, file: `pasted-images/${id}.png`, terminal: 't7', app: 'claude', time: t, width: 1600, height: 900, scale: 1, sha: 'x', ...extra };
};

test('parseCounts reads counts and gone, skips bad lines', () => {
  const m = parseCounts('5-001 2\n6-000 gone\n../x 1\n7-000 -1\n8-000 2.5\n9-000\n\n10-001 0\n');
  assert.deepEqual([...m], [['5-001', 2], ['6-000', 'gone'], ['10-001', 0]]);
});

test('parseCounts of nothing is empty', () => {
  assert.equal(parseCounts('').size, 0);
  assert.equal(parseCounts(undefined).size, 0);
});

test('toDrop drops at the third prompt, keeps before', () => {
  const e = [meta(3, { id: '3-001' }), meta(2, { id: '2-001' }), meta(1)];
  const c = new Map([['3-001', 2], ['2-001', 3], ['1-001', 9]]);
  assert.deepEqual(toDrop(e, c), ['2-001', '1-001']);
});

test('toDrop drops gone agents and keeps unknown counts', () => {
  const e = [meta(2, { id: '2-001' }), meta(1)];
  assert.deepEqual(toDrop(e, new Map([['2-001', 'gone']])), ['2-001']);
});

test('toDrop caps at 20, counting survivors only', () => {
  const e = [];
  for (let i = 23; i >= 1; i--) e.push(meta(i, { id: `${i}-001` }));
  const c = new Map([['23-001', 3], ['22-001', 'gone']]);
  assert.deepEqual(toDrop(e, c).sort(), ['1-001', '22-001', '23-001']);
});

test('parseEntries newest first and skips bad', () => {
  const texts = [JSON.stringify(meta(1)), '{', JSON.stringify(meta(3)), JSON.stringify({ id: 'x' })];
  assert.deepEqual(parseEntries(texts).map((e) => e.id), ['3-001', '1-001']);
});

test('parseEntries keeps a good entry', () => {
  assert.deepEqual(parseEntries([JSON.stringify(meta(1))]).map((e) => e.id), ['1-001']);
});

const rejects = (extra) => assert.deepEqual(parseEntries([JSON.stringify(meta(1, extra))]), []);

test('parseEntries rejects an id that is not <epoch>-NNN', () => {
  rejects({ id: '../settings' }); // its file would be pasted-images/../settings.png
  rejects({ id: '../settings', file: 'pasted-images/1-001.png' });
  rejects({ id: '1-01' });
  rejects({ id: '1-0001' });
  rejects({ id: 'a1-001' });
  rejects({ id: 1001 });
});

test('parseEntries rejects a terminal that is not a non-empty string', () => {
  rejects({ terminal: '' });
  rejects({ terminal: 7 });
  rejects({ terminal: ['t7'] });
});

test('parseEntries rejects a width or height that is not a finite number above 0', () => {
  rejects({ width: '1600' });
  rejects({ width: 0 });
  rejects({ width: -5 });
  rejects({ height: '900' });
  rejects({ height: 0 });
  rejects({ height: true });
  const big = JSON.stringify(meta(1)).replace('"width":1600', '"width":1e999'); // Infinity
  assert.deepEqual(parseEntries([big]), []);
});

test('parseEntries rejects a file other than pasted-images/<id>.png', () => {
  rejects({ file: 'pasted-images/2-001.png' });
  rejects({ file: '/etc/passwd' });
  rejects({ file: 'pasted-images/1-001.json' });
  rejects({ file: null });
});

test('leftovers: a png with no json, older than 60 s', () => {
  const now = 1000 * 1000;
  const names = ['900-000.png', '939-000.png', '941-000.png', '900-001.png', '900-001.json'];
  assert.deepEqual(logic.leftovers(names, now), ['900-000.png', '939-000.png']);
});

test('leftovers: dated temp files older than 10 min', () => {
  const now = 1000 * 1000;
  const names = ['.tmp-399-123.png', '.tmp-399-123.json', '.tmp-401-7.png', '.tmp-401-7.json', '.tmp-900-8.png'];
  assert.deepEqual(logic.leftovers(names, now), ['.tmp-399-123.png', '.tmp-399-123.json']);
});

test('leftovers: an old png that still has its json stays', () => {
  assert.deepEqual(logic.leftovers(['100-001.png', '100-001.json'], 1000 * 1000), []);
});

test('leftovers: a sessions file with no json, older than 60 s', () => {
  const now = 1000 * 1000;
  const names = ['900-000.sessions', '941-000.sessions', '900-001.sessions', '900-001.json', '900-001.png'];
  assert.deepEqual(logic.leftovers(names, now), ['900-000.sessions']);
});

test('leftovers: everything else stays', () => {
  const now = 1e12;
  const names = ['.tmp-123.png', '.tmp-x-1.png', '.lock', '.lock.stale-9', 'a.png', '1-01.png', '1-001.jpg',
    '1-001.json', '../1-001.png', '.tmp-1-2.txt', 'settings.json', '1-01.sessions', '.1-001.sessions', 'x.sessions'];
  assert.deepEqual(logic.leftovers(names, now), []);
});

test('leftovers: a future epoch is never old', () => {
  assert.deepEqual(logic.leftovers(['2000-000.png', '.tmp-2000-1.png', '2000-000.sessions'], 1000 * 1000), []);
});

// The same checks on both copies of fit().
for (const [name, f] of [['pasted', fit], ['image-pop', pop.fit]]) {
  test(`fit (${name}) never upscales`, () => {
    assert.deepEqual(f(100, 50, 207, 180), { w: 100, h: 50 });
    assert.deepEqual(f(2000, 1000, 207, 180), { w: 207, h: 104 });
  });

  test(`fit (${name}) clamps to at least 1`, () => {
    assert.deepEqual(f(2000, 1, 207, 180), { w: 207, h: 1 });
  });
}

test('parseEntries same time sorted by id descending', () => {
  const texts = [meta(5, { id: '5-001' }), meta(5, { id: '5-002' })].map((m) => JSON.stringify(m));
  assert.deepEqual(parseEntries(texts).map((e) => e.id), ['5-002', '5-001']);
});

test('sizes rail and empty are nothing', () => {
  assert.deepEqual(sizes([meta(1)], 159), { height: 0, items: [] });
  assert.deepEqual(sizes([], 373), { height: 0, items: [] });
  assert.equal(sizes([meta(1)], 160).items.length, 1);
});

test('sizes lists every image at full inner width, aspect kept, newest first', () => {
  const es = [3, 2, 1].map((i) => meta(i, { id: `${i}-001`, width: 3000, height: 1000 }));
  const s = sizes(es, 373);
  assert.deepEqual(s.items, [
    { id: '3-001', w: 341, h: 114 },
    { id: '2-001', w: 341, h: 114 },
    { id: '1-001', w: 341, h: 114 },
  ]);
  assert.equal(s.height, 32 + 3 * 114 + 2 * 8 + 12);
});

test('sizes caps each image at its pixel size and 240 tall', () => {
  const es = [meta(2, { id: '2-001', width: 200, height: 100, scale: 2 }), meta(1, { width: 1000, height: 3000 })];
  const s = sizes(es, 373);
  assert.deepEqual(s.items, [{ id: '2-001', w: 200, h: 100 }, { id: '1-001', w: 80, h: 240 }]);
  assert.equal(s.height, 32 + 100 + 8 + 240 + 12);
});

test('sizes goes by pixels, not scale', () => {
  const a = sizes([meta(1, { width: 382, height: 190, scale: 2 })], 373);
  const b = sizes([meta(1, { width: 382, height: 190, scale: 1 })], 373);
  assert.deepEqual(a.items, [{ id: '1-001', w: 341, h: 170 }]);
  assert.deepEqual(b, a);
});

test('heightPlan sets the height only when the section turns on or off', () => {
  const plan = logic.heightPlan;
  assert.equal(plan(false, true, 0, 300, 200), 300); // on: remembered
  assert.equal(plan(false, true, 0, null, 200), 200); // on: default
  assert.equal(plan(true, false, 250, 300, 200), 0); // off
  assert.equal(plan(true, true, 123, 300, 200), null); // a drag is never fought
  assert.equal(plan(true, true, 0, 300, 200), null);
  assert.equal(plan(false, false, 0, 300, 200), null);
});

test('heightPlan first look never resizes an open block', () => {
  const plan = logic.heightPlan;
  assert.equal(plan(undefined, true, 260, 260, 200), null); // a drag survives a reload
  assert.equal(plan(undefined, true, 181, null, 200), null); // open with images: leave it
  assert.equal(plan(undefined, true, 0, 300, 200), 300);
  assert.equal(plan(undefined, true, 0, null, 200), 200);
  assert.equal(plan(undefined, false, 181, 300, 200), 0); // images gone while away
  assert.equal(plan(undefined, false, 0, 300, 200), null);
});

test('uniqueImages shows each sha once, at its newest copy', () => {
  const es = [
    meta(5, { id: '5-001', sha: 'x', terminal: 't1' }),
    meta(4, { id: '4-001', sha: 'y' }),
    meta(3, { id: '3-001', sha: 'x', terminal: 't2' }),
    meta(2, { id: '2-001', sha: undefined }),
    meta(1, { id: '1-001', sha: '' }),
    meta(0, { id: '0-001', sha: null }),
  ];
  assert.deepEqual(logic.uniqueImages(es).map((e) => e.id), ['5-001', '4-001', '2-001', '1-001', '0-001']);
});

test('uniqueImages shows an older copy once the newest is gone', () => {
  const es = [meta(4, { id: '4-001', sha: 'y' }), meta(3, { id: '3-001', sha: 'x', terminal: 't2' })];
  assert.deepEqual(logic.uniqueImages(es).map((e) => e.id), ['4-001', '3-001']);
});

// dragged(shown, was, px, asked, settling, now) -> { save, asked }
test('dragged: the mod resize landing is not a drag, and stops trusting asked', () => {
  const d = logic.dragged;
  assert.deepEqual(d(true, 0, 300, 300, 2000, 1000), { save: null, asked: null }); // lands
  assert.deepEqual(d(true, 0, 299, 300, 2000, 1000), { save: null, asked: null }); // lands within 1 px
  assert.deepEqual(d(true, 0, 250, 300, 2000, 1000), { save: null, asked: 300 }); // settling: still ours
});

test('dragged: a later drag to within 1 px of the mod height is saved', () => {
  const d = logic.dragged;
  assert.deepEqual(d(true, 380, 300, null, 2000, 5000), { save: 300, asked: null }); // landed earlier
  assert.deepEqual(d(true, 380, 301, 300, 2000, 5000), { save: 301, asked: null }); // never landed, window over
});

test('dragged: an open block dragged after settling is saved', () => {
  assert.deepEqual(logic.dragged(true, 300, 380, null, 0, 5000), { save: 380, asked: null });
  assert.deepEqual(logic.dragged(true, 0, 380, null, 0, 5000), { save: 380, asked: null }); // reopened by hand
});

test('dragged: a 0 px drag is not remembered', () => {
  assert.deepEqual(logic.dragged(true, 300, 0, null, 0, 5000), { save: null, asked: null });
});

test('dragged: a change while hidden or empty, or on first look, is not saved', () => {
  const d = logic.dragged;
  assert.deepEqual(d(false, 300, 380, null, 0, 5000), { save: null, asked: null });
  assert.deepEqual(d(undefined, 300, 380, null, 0, 5000), { save: null, asked: null });
  assert.deepEqual(d(true, undefined, 380, null, 0, 5000), { save: null, asked: null });
});

test('dragged: no change saves nothing and keeps asked only while settling', () => {
  const d = logic.dragged;
  assert.deepEqual(d(true, 300, 300, null, 0, 5000), { save: null, asked: null });
  assert.deepEqual(d(true, 0, 0, 300, 2000, 1000), { save: null, asked: 300 });
  assert.deepEqual(d(true, 0, 0, 300, 2000, 3000), { save: null, asked: null });
});

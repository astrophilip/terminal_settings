// Pure logic for the pasted-images widget; no imports or I/O.

const ID = /^\d+-\d{3}$/;
const positive = (n) => Number.isFinite(n) && n > 0;

// A meta whose id and file name its own image in pasted-images/ (ids reach unlink).
const valid = (m) => !!m && typeof m === 'object' && typeof m.id === 'string' && ID.test(m.id)
  && m.file === `pasted-images/${m.id}.png` && typeof m.terminal === 'string' && m.terminal !== ''
  && positive(m.width) && positive(m.height);

// Parse meta JSON texts, newest first, skipping bad ones.
export function parseEntries(texts) {
  const out = [];
  for (const t of texts) {
    let m;
    try { m = JSON.parse(t); } catch { continue; }
    if (valid(m)) out.push(m);
  }
  const num = (m) => (typeof m.time === 'number' ? m.time : 0);
  return out.sort((a, b) => num(b) - num(a) || (a.id < b.id ? 1 : a.id > b.id ? -1 : 0));
}

// Folder names to delete: <epoch>-NNN.png or .sessions with no .json past 60 s, .tmp-<epoch>-<pid>.* past 10 min.
export function leftovers(names, now) {
  const has = new Set(names);
  const old = (epoch, ms) => now - Number(epoch) * 1000 > ms;
  return names.filter((n) => {
    let m = /^((\d+)-\d{3})\.(png|sessions)$/.exec(n);
    if (m) return !has.has(m[1] + '.json') && old(m[2], 60000);
    m = /^\.tmp-(\d+)-\d+\.(png|json)$/.exec(n);
    return !!m && old(m[1], 600000);
  });
}

// prompt-count.sh output ("ID N" or "ID gone" lines) as id -> count or 'gone'.
export function parseCounts(text) {
  const out = new Map();
  for (const line of String(text ?? '').split('\n')) {
    const m = /^(\d+-\d{3}) (\d+|gone)$/.exec(line.trim());
    if (m) out.set(m[1], m[2] === 'gone' ? 'gone' : Number(m[2]));
  }
  return out;
}

// Ids to drop (entries newest first): agent gone, the third prompt since the paste, or past 20 kept.
export function toDrop(entries, counts) {
  const drop = [];
  let kept = 0;
  for (const e of entries) {
    const c = counts.get(e.id);
    if (c === 'gone' || c >= 3 || kept >= 20) drop.push(e.id);
    else kept++;
  }
  return drop;
}

// Scale to fit within maxW x maxH, never up, rounded. Same as fit() in mods/image-pop/logic.js.
export function fit(w, h, maxW, maxH) {
  const k = Math.min(1, maxW / w, maxH / h);
  return { w: Math.max(1, Math.round(w * k)), h: Math.max(1, Math.round(h * k)) };
}

// A list in a boxW-wide block, newest first: each image at the inner width, aspect kept,
// at most its pixel size and 240 tall. height: header + images + 8 px gaps + bottom padding.
export function sizes(entries, boxW) {
  if (boxW < 160 || !entries.length) return { height: 0, items: [] };
  const items = entries.map((e) => ({ id: e.id, ...fit(e.width, e.height, boxW - 32, 240) }));
  const height = 32 + items.reduce((n, it) => n + it.h, 0) + 8 * (items.length - 1) + 12;
  return { height, items };
}

// Height to set when the section turns on or off (prev undefined: first look), else null.
// An open block is never resized: not on a reload, not against a drag.
export function heightPlan(prev, show, px, remembered, fallback) {
  if (show === prev) return null;
  if (!show) return px > 0 ? 0 : null;
  if (px > 0) return null;
  return remembered > 0 ? remembered : fallback;
}

// Height to remember after the layout px went was -> px, and asked from now on. The mod's resize
// is trusted only while settling and until it lands; a 0 px block or a closed section is never saved.
export function dragged(shown, was, px, asked, settling, now) {
  const waiting = asked != null && now < settling ? asked : null;
  if (px === was) return { save: null, asked: waiting };
  if (waiting != null) return { save: null, asked: Math.abs(px - waiting) <= 1 ? null : waiting };
  return { save: shown === true && was != null && px > 0 ? px : null, asked: null };
}

// One entry per picture, at its newest copy's place (entries newest first); no sha, no grouping.
export function uniqueImages(entries) {
  const seen = new Set();
  return entries.filter((e) => {
    if (!e.sha) return true;
    if (seen.has(e.sha)) return false;
    seen.add(e.sha);
    return true;
  });
}

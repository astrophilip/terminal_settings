// Pure logic for the image popup; no imports or I/O.

const positive = (n) => Number.isFinite(n) && n > 0;

// Scale to fit within maxW x maxH, never up, rounded. Same as fit() in mods/pasted/logic.js.
export function fit(w, h, maxW, maxH) {
  const k = Math.min(1, maxW / w, maxH / h);
  return { w: Math.max(1, Math.round(w * k)), h: Math.max(1, Math.round(h * k)) };
}

// Props or a request -> {file, w, h} with a file name and a positive size, or null.
export function picture(r) {
  return typeof r?.file === 'string' && positive(r.w) && positive(r.h) ? { file: r.file, w: r.w, h: r.h } : null;
}

// The image viewer's request.json text -> {file, w, h}, or null; file is a copy in popup-image/.
export function parseRequest(text) {
  let r;
  try { r = JSON.parse(text); } catch { return null; }
  const p = picture(r);
  return p && /^popup-image\/\d+\.(png|gif|jpg)$/.test(p.file) ? p : null;
}

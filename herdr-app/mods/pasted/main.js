// Sidebar section: images pasted into agents, newest first, each at the inner width.
import { View, div, image } from "gpui-kit";
import { v_flex, h_flex } from "gpui-base";
import { layout, run, theme, appHome, checking, openOverlay, watchFolder, settings, exec } from "herdr";
import * as fs from "fs/promises";
import { parseEntries, parseCounts, toDrop, sizes, heightPlan, uniqueImages, leftovers, dragged } from "./logic.js";

const HEIGHT = "pasted.height"; // the user's dragged height, layout px

function find(node, id) {
  if (node?.id === id) return node;
  for (const child of node?.children ?? []) {
    const found = find(child, id);
    if (found) return found;
  }
  return null;
}

// Same keys and values, one level deep.
const same = (a, b) => {
  const ka = Object.keys(a), kb = Object.keys(b);
  return ka.length === kb.length && ka.every((k) => a[k] === b[k]);
};

export default class extends View {
  init(_props, cx) {
    this.dir = appHome() + "/pasted-images";
    this.entries = [];
    this.ok = false; // true after a good folder read
    this.gone = new Set(); // dropped ids whose files may still be on disk
    this.asked = null; // height last set with layout.resize, until it lands
    this.settling = 0; // until then a size change is ours, not a drag
    this.shown = undefined; // section last on or off (undefined: not looked yet)
    this.px = undefined; // the block's layout px at the last render
    this.boxW = null; // the open block's measured width in layout px
    this.seq = 0; // latest folder read
    this.bad = new Map(); // meta name -> failed reads in a row
    if (checking()) return;
    localStorage.removeItem("pasted.state"); // the old status-based counter
    cx.spawn(async (cx) => {
      await fs.mkdir(this.dir, { recursive: true }).catch(() => {});
      for (;;) {
        let paths = null;
        try {
          const watch = watchFolder(this.dir);
          await this.load(cx).catch(() => {});
          paths = await watch;
        } catch {}
        // Failed watch: remake the folder and wait; an empty batch: wait so it can't spin.
        if (!paths) {
          await fs.mkdir(this.dir, { recursive: true }).catch(() => {});
          await cx.sleep(5000);
        } else if (!paths.length) await cx.sleep(1000);
      }
    });
    // Every 2 s: read the folder (ln-made files fire no watch event); never waits on a count.
    cx.spawn(async (cx) => {
      for (;;) {
        await this.load(cx, true).catch(() => {});
        await cx.sleep(2000);
      }
    });
    // Count prompts since each paste: one count at a time, 2 s after the last.
    cx.spawn(async (cx) => {
      for (;;) {
        await this.count(cx).catch(() => {});
        await cx.sleep(2000);
      }
    });
  }

  // Folder names; remakes a deleted folder and tries once more. Null if it can't be read.
  async list() {
    try { return await fs.readdir(this.dir); } catch {}
    await fs.mkdir(this.dir, { recursive: true }).catch(() => {});
    try { return await fs.readdir(this.dir); } catch { return null; }
  }

  // Reads the meta files, newest first; keeps the last entries if anything can't be read.
  // round: the 2 s loop's read, the only one that counts a meta's failed reads.
  async load(cx, round = false) {
    const seq = ++this.seq;
    const names = await this.list();
    let failed = !names;
    const texts = [];
    if (names) {
      // A killed paste-catch.sh's files, or half a drop.
      for (const n of leftovers(names, Date.now())) fs.unlink(`${this.dir}/${n}`).catch(() => {});
      for (const n of this.bad.keys()) if (!names.includes(n)) this.bad.delete(n);
    }
    for (const n of names ?? []) {
      if (n.startsWith(".") || !n.endsWith(".json")) continue;
      const p = `${this.dir}/${n}`;
      try {
        texts.push(await fs.readFile(p, "utf8"));
        this.bad.delete(n);
      } catch {
        // Errors carry no code: gone since readdir is skipped, else keep the last good entries.
        if (await fs.exists(p).catch(() => true)) {
          // Unreadable 3 rounds in a row: read on without it.
          const k = (this.bad.get(n) ?? 0) + (round ? 1 : 0);
          if (round) this.bad.set(n, k);
          if (k < 3) failed = true;
        }
      }
    }
    if (seq !== this.seq) return; // a newer read is under way
    if (failed) { this.ok = false; return; }
    const entries = parseEntries(texts);
    const ids = new Set(entries.map((e) => e.id));
    for (const id of this.gone) if (!ids.has(id)) this.gone.delete(id);
    const next = entries.filter((e) => !this.gone.has(e.id));
    const changed = next.map((e) => e.id).join() !== this.entries.map((e) => e.id).join();
    const first = !this.ok; // first good read: an empty folder closes the section now
    this.entries = next;
    this.ok = true;
    if (changed || first) cx.notify();
  }

  // Drops images whose agent ended or got its third prompt since the paste.
  async count(cx) {
    if (!this.ok || !this.entries.length) return;
    const r = await exec("/bin/bash", [appHome() + "/scripts/prompt-count.sh", this.dir], { timeout: 15000 });
    const drop = toDrop(this.entries, parseCounts(r.stdout));
    if (!drop.length) return;
    const gone = new Set(drop);
    for (const id of drop) {
      this.gone.add(id);
      for (const ext of ["png", "json", "sessions"]) fs.unlink(`${this.dir}/${id}.${ext}`).catch(() => {});
    }
    this.entries = this.entries.filter((e) => !gone.has(e.id));
    cx.notify();
  }

  open(e) {
    // Pixel size, the same cap as the sidebar image, so the popup is never smaller.
    openOverlay({
      mod: "pasted-view",
      kind: "dialog",
      frame: "none",
      width: 0.9,
      height: 0.9,
      props: { file: e.file, w: e.width, h: e.height },
    });
  }

  // image() takes no pointer handlers (gpui-kit.d.ts): a div of the image's size gets the click.
  pic(e, w, h) {
    return div()
      .id(`pic-${e.id}`)
      .flex_none()
      .w(w)
      .h(h)
      .cursor_pointer()
      .on_click(() => this.open(e))
      .child(image(e.file).w(w).h(h).rounded(4));
  }

  remembered() {
    const n = Number(localStorage.getItem(HEIGHT));
    return n > 0 ? n : null;
  }

  // Block width in layout px; a 0-wide or 0-high box (sidebar hidden, section closed) is ignored.
  sized(size, cx) {
    const z = Number(settings()?.zoom) || 1;
    const w = Math.round(size.width / z), h = Math.round(size.height / z);
    if (w <= 0 || h <= 0 || w === this.boxW) return;
    this.boxW = w;
    cx.notify();
  }

  render(cx) {
    const t = theme();
    const root = layout();
    const node = find(root, "pasted");
    const px = node?.size?.px ?? 0;
    // The block's own width while open; closed (0 px), the sidebar's.
    const boxW = px > 0 && this.boxW ? this.boxW : find(root, "sidebar")?.size?.px ?? 268;
    // Each picture once, at its newest copy; every copy keeps its own lifetime.
    const pics = uniqueImages(this.entries);
    const show = pics.length > 0 && boxW >= 160;
    // The layout px changing while open, not by our resize, is the user's drag.
    if (node) {
      const d = dragged(this.shown, this.px, px, this.asked, this.settling, Date.now());
      this.asked = d.asked;
      this.px = px;
      if (d.save != null && d.save !== this.remembered()) localStorage.setItem(HEIGHT, String(d.save));
    }
    // Set the height only when the section turns on or off; never fight a drag.
    if (this.ok && node) {
      // Default: the list's natural height, at most 400.
      const fallback = Math.min(sizes(pics, boxW).height, 400);
      const to = heightPlan(this.shown, show, px, this.remembered(), fallback);
      this.shown = show;
      if (to != null) {
        this.asked = to;
        this.settling = Date.now() + 1000;
        run("layout.resize", { id: "pasted", px: to });
      }
    }
    const s = sizes(pics, boxW);
    const el = v_flex()
      .id("pasted-root")
      .size_full()
      .overflow_hidden()
      .on_size_change((size, cx) => this.sized(size, cx));
    if (!s.items.length) return el;
    const byId = new Map(pics.map((e) => [e.id, e]));
    return el
      .border_t(1)
      .border_color(t.border)
      .child(
        // 31 + the 1 px border: the 32 px header sizes() counts.
        h_flex()
          .h(31)
          .px(16)
          .flex_none()
          .items_center()
          .child(div().text_size(11.5).font_medium().text_color(t.dim).child("Pasted")),
      )
      // Newest first; scrolls when taller than the block.
      .child(
        v_flex()
          .id("pasted-list")
          .flex_1()
          .min_h(0)
          .px(16)
          .pb(12)
          .gap(8)
          .overflow_y_scrollbar()
          .children(s.items.map((it) => this.pic(byId.get(it.id), it.w, it.h))),
      );
  }
}

// Sidebar section: images pasted into agents, newest first, each at the inner width.
// Opened with props.file, the full-size view of one image instead.
import { View, div, svg, image } from "gpui-kit";
import { v_flex, h_flex } from "gpui-base";
import { layout, run, theme, appHome, checking, openOverlay, closeOverlay, props, watchFolder, settings, exec } from "herdr";
import * as fs from "fs/promises";
import { parseEntries, parseCounts, toDrop, fit, sizes, heightPlan, uniqueImages, leftovers, dragged } from "./logic.js";

const HEIGHT = "pasted.height"; // the user's dragged height, layout px

function find(node, id) {
  if (node?.id === id) return node;
  for (const child of node?.children ?? []) {
    const found = find(child, id);
    if (found) return found;
  }
  return null;
}

export default class extends View {
  init(_props, cx) {
    if (props()?.file) return;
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
    this.hovered = null; // id of the image under the pointer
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
    if (drop.length) this.forget(drop, cx);
  }

  // Drops these ids from the list and deletes their files.
  forget(ids, cx) {
    const gone = new Set(ids);
    for (const id of ids) {
      this.gone.add(id);
      for (const ext of ["png", "json", "sessions"]) fs.unlink(`${this.dir}/${id}.${ext}`).catch(() => {});
    }
    this.entries = this.entries.filter((e) => !gone.has(e.id));
    cx.notify();
  }

  open(e) {
    // The whole window: view() draws its own backdrop and card.
    openOverlay({
      mod: "pasted",
      kind: "dialog",
      frame: "none",
      width: 1,
      height: 1,
      props: { file: e.file, w: e.width, h: e.height },
    });
  }

  // The image on a card over a dark backdrop; Esc or a click beside it closes.
  view(p) {
    const t = theme();
    const root = v_flex()
      .id("view")
      .size_full()
      .items_center()
      .justify_center()
      .bg("#000000b3")
      .on_size_change((size, cx) => {
        // Window px to layout px.
        const z = Number(settings()?.zoom) || 1;
        const w = size.width / z, h = size.height / z;
        if (this.box && this.box.w === w && this.box.h === h) return;
        this.box = { w, h };
        cx.notify();
      })
      .on_click(() => closeOverlay(p.overlay));
    if (!this.box || !(p.w > 0) || !(p.h > 0)) return root;
    // Room for the image: 40 px margins, 8 px padding and the 1 px border.
    const room = (n) => n - 2 * (40 + 8 + 1);
    const s = fit(p.w, p.h, room(this.box.w), room(this.box.h));
    return root.child(
      v_flex()
        .id("card")
        .flex_none()
        .p(8)
        .bg(t.popover)
        .border_1()
        .border_color(t.input)
        .rounded(10)
        .shadow_lg()
        // A press on the card never reaches the backdrop's click.
        .on_mouse_down("left", (_e, cx) => cx.stop_propagation())
        .child(image(p.file).w(s.w).h(s.h).rounded(4)),
    );
  }

  // image() takes no pointer handlers (gpui-kit.d.ts): a div of the image's size gets the click.
  // Hovered, an × in the corner deletes every copy of the picture.
  pic(e, w, h) {
    return div()
      .id(`pic-${e.id}`)
      .relative()
      .flex_none()
      .w(w)
      .h(h)
      .cursor_pointer()
      .on_hover((on, cx) => {
        if (on) this.hovered = e.id;
        else if (this.hovered === e.id) this.hovered = null;
        cx.notify();
      })
      .on_click(() => this.open(e))
      .child(image(e.file).w(w).h(h).rounded(4))
      .when(this.hovered === e.id, (el) => el.child(
        div()
          .id(`del-${e.id}`)
          .absolute()
          .top(Math.min(4, Math.max(0, Math.round((h - 18) / 2))))
          .right(4)
          .size(18)
          .rounded(9)
          .flex()
          .items_center()
          .justify_center()
          .bg("#000000b3")
          .text_color("#ffffff")
          .hover((s) => s.bg("#000000"))
          .on_click((_e, cx) => {
            cx.stop_propagation();
            // Every copy, so an older one doesn't take its place.
            this.forget(this.entries.filter((x) => x.id === e.id || (e.sha && x.sha === e.sha)).map((x) => x.id), cx);
          })
          .child(svg("mods/pane/close.svg").size(12)),
      ));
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
    const p = props();
    if (p?.file) return this.view(p);
    const t = theme();
    const root = layout();
    const node = find(root, "pasted");
    const px = node?.size?.px ?? 0;
    // The block's own width while open; closed (0 px), the sidebar's.
    const boxW = px > 0 && this.boxW ? this.boxW : find(root, "sidebar")?.size?.px ?? 268;
    // Each picture once, at its newest copy; every copy keeps its own lifetime.
    const pics = uniqueImages(this.entries);
    const show = pics.length > 0 && boxW >= 160;
    const s = sizes(pics, boxW);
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
      const fallback = Math.min(s.height, 400);
      const to = heightPlan(this.shown, show, px, this.remembered(), fallback);
      this.shown = show;
      if (to != null) {
        this.asked = to;
        this.settling = Date.now() + 1000;
        run("layout.resize", { id: "pasted", px: to });
      }
    }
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

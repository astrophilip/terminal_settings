// Popup: one image on a card over a dark backdrop; Esc or a click beside it closes.
// Opened with props {file, w, h} (pasted), or by mod.open after the image viewer writes popup-image/request.json.
import { View, image } from "gpui-kit";
import { v_flex } from "gpui-base";
import { theme, appHome, checking, closeOverlay, props, settings } from "herdr";
import * as fs from "fs/promises";
import { fit, picture, parseRequest } from "./logic.js";

export default class extends View {
  init(_props, cx) {
    this.pic = picture(props());
    if (this.pic || checking()) return;
    cx.spawn(async (cx) => {
      const path = appHome() + "/popup-image/request.json";
      const text = await fs.readFile(path, "utf8").catch(() => null);
      fs.unlink(path).catch(() => {}); // read once: a later open has nothing stale
      this.pic = parseRequest(text);
      if (this.pic) cx.notify();
      else closeOverlay(props()?.overlay);
    });
  }

  render() {
    const t = theme();
    const p = this.pic;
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
      .on_click(() => closeOverlay(props()?.overlay));
    if (!this.box || !p) return root;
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
}

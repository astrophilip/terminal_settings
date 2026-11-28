// Full-size popup for one pasted image; any click closes it.
import { View, image } from "gpui-kit";
import { v_flex } from "gpui-base";
import { props, closeOverlay, settings } from "herdr";

// Scale to fit within maxW x maxH, never up, rounded.
const fit = (w, h, maxW, maxH) => {
  const k = Math.min(1, maxW / w, maxH / h);
  return { w: Math.max(1, Math.round(w * k)), h: Math.max(1, Math.round(h * k)) };
};

export default class extends View {
  init() {
    this.box = null;
  }

  render() {
    const p = props() ?? {};
    const root = v_flex()
      .id("root")
      .size_full()
      .items_center()
      .justify_center()
      .on_size_change((size, cx) => {
        // Window px to layout px.
        const z = Number(settings()?.zoom) || 1;
        const w = size.width / z, h = size.height / z;
        if (this.box && this.box.w === w && this.box.h === h) return;
        this.box = { w, h };
        cx.notify();
      })
      .on_click(() => {
        if (p.overlay) closeOverlay(p.overlay);
      });
    if (!this.box || !p.file || !(p.w > 0) || !(p.h > 0)) return root;
    const s = fit(p.w, p.h, this.box.w, this.box.h);
    return root.child(image(p.file).w(s.w).h(s.h).rounded(4));
  }
}

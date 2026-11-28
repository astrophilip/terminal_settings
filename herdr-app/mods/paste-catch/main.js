// cmd-v: paste first, then save the clipboard's image for the pasted widget.
import { View, div } from "gpui-kit";
import { run, nextCommand, checking, appHome, agents, focused, exec } from "herdr";

export default class extends View {
  init(_props, cx) {
    if (checking()) return;
    cx.spawn(async () => {
      for (;;) {
        const c = await nextCommand();
        if (c !== "paste") continue;
        const at = String(Date.now());
        // A throw here must not end the loop, or cmd-v stops pasting.
        try {
          run("terminal.paste");
          const f = focused();
          const addr = f?.shown ?? f?.terminal;
          const a = addr && agents().find((x) => x.address === addr);
          if (!a) continue;
          // Busy at the key press; the script's own probe runs too late for a fast Enter.
          const busy = a.status === "working" || a.status === "blocked" ? "1" : "0";
          // Detached: the script returns at once and never delays the next paste.
          const home = appHome();
          exec("/bin/bash", [home + "/scripts/paste-catch.sh", home + "/pasted-images", a.address, a.app ?? a.program?.key ?? "", at, busy]).catch(() => {});
        } catch {}
      }
    });
  }

  render() {
    return div();
  }
}

#!/usr/bin/env python3
"""Image viewer for a terminal pane: chafa kitty graphics, sized to the pane.

←/→ or a click on ❮ ❯ flips, x drops the shown image, q quits, a click on the image opens it
in herdr-app's image-pop popup. The file name goes in the pane title. Needs chafa.
"""
USAGE = """\
usage: image-view.py [--fifo FIFO] IMAGE...
       image-view.py --send FIFO IMAGE
  --fifo FIFO   listen on this named pipe for more images
  --send        hand IMAGE to the viewer on FIFO; exit 0 sent, 1 no viewer,
                2 bad arguments or a newline in the path, 3 other error"""
import errno
import fcntl
import os
import re
import select
import signal
import stat
import struct
import subprocess
import sys
import termios
import time
import tty

RESIZE_SETTLE = 0.12   # seconds without a resize before redrawing

MUTED_FG = "\x1b[38;2;109;112;132m"
BRIGHT = "\x1b[38;2;216;218;232m"    # active arrow
DIM = "\x1b[38;2;58;60;78m"          # arrow at the end
HOVER = "\x1b[38;2;179;225;167m"            # hovered outline: herdr-app's focused-pane accent
HOVER_REMOVE = "\x1b[38;2;247;118;142m"     # hovered remove outline: red
RESET = "\x1b[0m"

BOX = "╭─╮│╰╯"      # corners and sides
FOOTER_ROWS = 3
REMOVE_LABEL = " x remove "
POINTER = "\x1b]22;{}\x1b\\"   # mouse pointer shape
POPUP_DIR = "popup-image"     # in the app home: the popup's copy of the image and request.json

# Save title, alt screen, hide cursor, SGR mouse clicks and motion.
ENTER = "\x1b[22;2t\x1b[?1049h\x1b[?25l\x1b[?1003h\x1b[?1006h"
LEAVE = POINTER.format("default") + "\x1b[?1006l\x1b[?1003l\x1b[?25h\x1b[?1049l\x1b[23;2t"
DELETE_IMAGES = "\x1b_Ga=d,d=A\x1b\\"

CSI = re.compile(rb"\x1b\[([0-?]*)[ -/]*([@-~])")
CSI_SO_FAR = re.compile(rb"\x1b\[[0-?]*[ -/]*")
KEYS = {"q": "quit", "x": "remove"}
KITTY_KEYS = {b"113": "quit", b"81": "quit", b"120": "remove", b"88": "remove"}
ARROWS = {ord("C"): "next", ord("D"): "prev"}


def parse_input(buf):
    """Terminal input -> (actions, unparsed tail for the next read)."""
    out, i = [], 0
    while i < len(buf):
        if buf[i] != 0x1b:
            key = KEYS.get(chr(buf[i]).lower())
            if key:
                out.append((key,))
            i += 1
            continue
        if i + 1 >= len(buf):
            return out, buf[i:]             # maybe a sequence start
        if buf[i + 1] == ord("O"):          # SS3 arrows
            if i + 2 >= len(buf):
                return out, buf[i:]
            if buf[i + 2] in ARROWS:
                out.append((ARROWS[buf[i + 2]],))
            i += 3
            continue
        if buf[i + 1] != ord("["):
            i += 1                          # alt+key: drop the ESC
            continue
        m = CSI.match(buf, i)
        if not m:
            if CSI_SO_FAR.fullmatch(buf, i):
                return out, buf[i:]         # incomplete
            i += 1                          # malformed: skip the ESC
            continue
        params, final = m.group(1), m.group(2)[0]
        if final in ARROWS:                 # any modifiers
            out.append((ARROWS[final],))
        elif final == ord("u"):
            key = KITTY_KEYS.get(params.split(b";")[0])
            if key:
                out.append((key,))
        elif final == ord("M") and params.startswith(b"<"):   # SGR mouse press or motion
            fields = params[1:].split(b";")
            if len(fields) == 3 and all(f.isdigit() for f in fields):
                button, col, row = map(int, fields)
                if button == 0:
                    out.append(("click", col, row))
                elif button & ~28 == 35:    # motion, no button held, any modifiers
                    out.append(("move", col, row))
        i = m.end()
    return out, b""


class Stack:
    """The images, oldest first, and the index of the one shown."""
    def __init__(self, paths):
        self.images = []
        self.idx = 0
        for p in paths:
            self.add(p)

    def add(self, path):
        """Show path, adding it if new. False if not a file."""
        path = os.path.abspath(path)
        if not os.path.isfile(path):
            return False
        if path not in self.images:
            self.images.append(path)
        self.idx = self.images.index(path)
        return True

    def remove(self):
        """Drop the shown image. False when none are left."""
        self.images.pop(self.idx)
        self.idx = max(0, min(self.idx, len(self.images) - 1))
        return bool(self.images)


def footer(idx, n, cols):
    """Boxed "❮  2 / 5  ❯ ... x remove": counter (col, text), buttons [(name, col, label, on)]."""
    counter = f"{idx + 1} / {n}"
    pad = max(0, min(2, (cols - len(counter) - 8) // 4))   # slimmer in narrow panes
    box = 3 + 2 * pad   # sides, glyph, padding
    gap = max(1, min(3, (cols - len(counter) - 2 * box) // 2))
    width = 2 * box + 2 * gap + len(counter)
    if width > cols:
        return (max(1, (cols - len(counter)) // 2 + 1), counter[:cols]), []
    start = (cols - width) // 2 + 1
    side = " " * pad
    buttons = [("prev", start, side + "❮" + side, idx > 0),
               ("next", start + width - box, side + "❯" + side, idx < n - 1)]
    remove_col = cols - len(REMOVE_LABEL) - 2
    if remove_col > start + width + 1:
        buttons.append(("remove", remove_col, REMOVE_LABEL, True))
    return (start + box + gap, counter), buttons


def target(buttons, top, col, row):
    """What's at col, row: "image" above row top, a switched-on button (rows top..top+2), or None."""
    if row < top:
        return "image"
    if row < top + FOOTER_ROWS:
        for name, c, label, on in buttons:
            if on and c <= col <= c + len(label) + 1:
                return name
    return None


def pointer(hover):
    """OSC 22: a hand over anything clickable."""
    return POINTER.format("pointer" if hover else "default")


def button_style(name, on, hovered):
    """(outline color, label color); hover lights only the outline."""
    if not on:
        return DIM, DIM
    label = MUTED_FG if name == "remove" else BRIGHT
    if hovered:
        return (HOVER_REMOVE if name == "remove" else HOVER), label
    return MUTED_FG, label


def render_footer(counter, buttons, top, hover):
    """The bottom rows (none without a counter) with hover's button lit, and the pointer to match."""
    if not counter:
        return pointer(hover)
    out = "".join(f"\x1b[{top + i};1H\x1b[2K" for i in range(FOOTER_ROWS))
    col, text = counter
    out += f"\x1b[{top + 1};{col}H{MUTED_FG}{text}{RESET}"
    tl, h, tr, v, bl, br = BOX
    for name, c, label, on in buttons:
        border, fg = button_style(name, on, name == hover)
        rows = [border + tl + h * len(label) + tr,
                border + v + fg + label + border + v,
                border + bl + h * len(label) + br]
        out += "".join(f"\x1b[{top + i};{c}H{r}{RESET}" for i, r in enumerate(rows))
    return out + pointer(hover)


def act(stack, action, buttons, top):
    """Apply one action. Returns "quit", "draw", "popup" or None."""
    kind = action[0]
    if kind == "quit":
        return "quit"
    if kind == "prev" and stack.idx > 0:
        stack.idx -= 1
        return "draw"
    if kind == "next" and stack.idx < len(stack.images) - 1:
        stack.idx += 1
        return "draw"
    if kind == "remove":
        return "draw" if stack.remove() else "quit"
    if kind == "click":
        name = target(buttons, top, action[1], action[2])
        if name == "image":
            return "popup"
        if name:
            return act(stack, (name,), buttons, top)
    return None


SOF = set(range(0xC0, 0xD0)) - {0xC4, 0xC8, 0xCC}   # JPEG frame headers


def jpeg_size(f):
    """(width, height) from a JPEG's frame header, or None; f is just past the start marker."""
    while True:
        if f.read(1) != b"\xff":
            return None
        marker = f.read(1)
        while marker == b"\xff":                         # fill bytes
            marker = f.read(1)
        if not marker or marker in (b"\xd9", b"\xda"):   # the end, or scan data before a frame
            return None
        m = marker[0]
        if m == 0x01 or 0xD0 <= m <= 0xD7:               # no length
            continue
        length = struct.unpack(">H", f.read(2))[0]
        if m in SOF:
            h, w = struct.unpack(">xHH", f.read(5))
            return w, h
        if length < 2:
            return None
        f.seek(length - 2, 1)


def image_size(path):
    """(width, height, extension) of a PNG, GIF or JPEG, or None."""
    try:
        with open(path, "rb") as f:
            head = f.read(24)
            if head[:8] == b"\x89PNG\r\n\x1a\n" and head[12:16] == b"IHDR":
                (w, h), ext = struct.unpack(">II", head[16:24]), "png"
            elif head[:6] in (b"GIF87a", b"GIF89a"):
                (w, h), ext = struct.unpack("<HH", head[6:10]), "gif"
            elif head[:3] == b"\xff\xd8\xff":
                f.seek(2)
                size, ext = jpeg_size(f), "jpg"
                if not size:
                    return None
                w, h = size
            else:
                return None
    except (OSError, struct.error):
        return None
    return (w, h, ext) if w > 0 and h > 0 else None


def app_home():
    """herdr-app's home, as herdr's appHome(): $HERDR_APP_HOME, else ~/.config/herdr-app."""
    return os.environ.get("HERDR_APP_HOME") or os.path.expanduser("~/.config/herdr-app")


def popup(path, home, herdr="herdr-app"):
    """Open path in the image-pop popup, through a copy in home: the herdr-app process, or None."""
    import json, shutil   # here, not at the top: --send starts quicker
    size = image_size(path)
    if not size:
        return None
    w, h, ext = size
    folder = os.path.join(home, POPUP_DIR)
    try:
        os.makedirs(folder, exist_ok=True)
        for old in os.listdir(folder):    # the last popup's copy
            try:
                os.unlink(os.path.join(folder, old))
            except OSError:
                pass
        name = f"{time.time_ns()}.{ext}"   # new each time, so the app's image cache can't show the last one
        shutil.copyfile(path, os.path.join(folder, name))
        tmp = os.path.join(folder, f".request-{os.getpid()}.json")
        with open(tmp, "w") as f:
            json.dump({"file": f"{POPUP_DIR}/{name}", "w": w, "h": h}, f)
        os.replace(tmp, os.path.join(folder, "request.json"))
        # Not waited for, so the viewer never stalls; the next Popen reaps it.
        return subprocess.Popen([herdr, "do", "mod.open", json.dumps({"name": "image-pop"})],
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL)
    except OSError:
        return None


def open_fifo(path):
    """Listen on the named pipe path, making it if missing. Returns (read_fd, keep_fd)."""
    os.makedirs(os.path.dirname(path) or ".", mode=0o700, exist_ok=True)
    try:
        os.mkfifo(path, 0o600)
    except FileExistsError:
        pass
    read_fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    if not stat.S_ISFIFO(os.fstat(read_fd).st_mode):
        os.close(read_fd)
        raise FileExistsError(errno.EEXIST, "not a named pipe", path)
    keep_fd = os.open(path, os.O_WRONLY | os.O_NONBLOCK)   # so reads never hit EOF
    return read_fd, keep_fd


def close_fifo(path, read_fd, keep_fd):
    """Close both ends; remove path if it's still this viewer's pipe."""
    mine = os.fstat(read_fd)
    os.close(keep_fd)
    os.close(read_fd)
    try:
        now = os.stat(path)
        if (now.st_dev, now.st_ino) == (mine.st_dev, mine.st_ino):
            os.unlink(path)
    except OSError:
        pass


SENT, NO_VIEWER, BAD_PATH, ERROR = 0, 1, 2, 3   # also --send's exit codes


def send(fifo, image):
    """Hand image to the viewer on fifo. Returns SENT, NO_VIEWER or BAD_PATH."""
    if "\n" in image:
        return BAD_PATH
    try:
        fd = os.open(fifo, os.O_WRONLY | os.O_NONBLOCK)
    except OSError as e:
        if e.errno in (errno.ENXIO, errno.ENOENT):   # no reader, or no pipe
            return NO_VIEWER
        raise
    try:
        if not stat.S_ISFIFO(os.fstat(fd).st_mode):
            return NO_VIEWER
        os.set_blocking(fd, True)
        data = os.fsencode(os.path.abspath(image)) + b"\n"
        while data:
            data = data[os.write(fd, data):]
    except BrokenPipeError:         # viewer just quit
        return NO_VIEWER
    finally:
        os.close(fd)
    return SENT


def hand_over(fifo, images):
    """Send images to a viewer already on fifo. False if there's none."""
    sent = False
    for image in images:
        result = send(fifo, image)
        if result == NO_VIEWER:
            return False
        sent = sent or result == SENT
    return sent


def split_lines(buf):
    """Pipe bytes -> (paths, unfinished tail)."""
    *lines, tail = buf.split(b"\n")
    return [os.fsdecode(line) for line in lines if line], tail


def title(name):
    """OSC 2 setting the terminal title."""
    return "\x1b]2;" + "".join(c for c in name if c.isprintable()) + "\x07"


def pane_title(stack):
    """"name.png", or "name.png  2/5" with 2+ images."""
    name = os.path.basename(stack.images[stack.idx])
    n = len(stack.images)
    return f"{name}  {stack.idx + 1}/{n}" if n > 1 else name


def chafa_command(path, cols, rows, probe=False):
    """chafa drawing the image over the pane. probe: ask the terminal its cell size."""
    probe_args = ["--probe=0.5", "--probe-mode=ctty"] if probe else ["--probe=off"]
    return (["chafa", "-f", "kitty"] + probe_args
            + ["--passthrough=none", "--animate=off", "--scale=max", "--align=mid,mid",
               f"--view-size={cols}x{max(1, rows - 1)}", path])   # a row for chafa's newline


def draw(stack, mouse=None):
    """Draw image, title and buttons. Returns (counter, buttons, top button row, hovered)."""
    rows, cols, xpixel, ypixel = struct.unpack("HHHH", fcntl.ioctl(1, termios.TIOCGWINSZ, bytes(8)))
    n, path = len(stack.images), stack.images[stack.idx]
    boxed = n > 1 and rows >= FOOTER_ROWS + 2
    top = rows - FOOTER_ROWS + 1 if boxed else rows + 1
    os.write(1, (DELETE_IMAGES + "\x1b[2J\x1b[1;1H" + title(pane_title(stack))).encode())
    # Straight to the pane, so chafa sees its pixel size; none (herdr-app): probe.
    done = subprocess.run(chafa_command(path, cols, min(rows, top), probe=not (xpixel and ypixel)),
                          stdin=subprocess.DEVNULL, stderr=subprocess.PIPE)
    out = "\x1b[?25l"
    if done.returncode != 0:
        msg = done.stderr.decode(errors="replace").strip() or "chafa failed"
        out += "\x1b[1;2H" + MUTED_FG + msg[: cols - 2] + RESET
    counter, buttons = footer(stack.idx, n, cols) if boxed else (None, [])
    hover = target(buttons, top, *mouse) if mouse else None
    out += render_footer(counter, buttons, top, hover)
    os.write(1, out.encode())
    return counter, buttons, top, hover


def run(stack, fifo_fd=None):
    """Show the stack until it's closed. Paths read from fifo_fd join it."""
    wake_r, wake_w = os.pipe()
    os.set_blocking(wake_w, False)

    def on_resize(signum, frame):
        try:
            os.write(wake_w, b"r")
        except BlockingIOError:
            pass

    signal.signal(signal.SIGWINCH, on_resize)
    mouse = None     # last reported (col, row)
    counter, buttons, top, hover = draw(stack)
    watch = [0, wake_r] + ([fifo_fd] if fifo_fd is not None else [])
    pending = None   # redraw time after a resize
    buf = fbuf = b""
    while True:
        timeout = None if pending is None else max(0.0, pending - time.monotonic())
        ready, _, _ = select.select(watch, [], [], timeout)
        redraw = False
        if wake_r in ready:
            os.read(wake_r, 1024)
            pending = time.monotonic() + RESIZE_SETTLE
        if pending is not None and time.monotonic() >= pending:
            pending, redraw = None, True
        if fifo_fd is not None and fifo_fd in ready:
            try:
                fbuf += os.read(fifo_fd, 4096)
            except BlockingIOError:
                pass
            paths, fbuf = split_lines(fbuf)
            for p in paths:
                redraw = stack.add(p) or redraw
        if 0 in ready:
            data = os.read(0, 4096)
            if not data:
                return
            actions, buf = parse_input(buf + data)
            for a in actions:
                if a[0] in ("click", "move"):
                    mouse = a[1:]
                result = act(stack, a, buttons, top)
                if result == "quit":
                    return
                if result == "popup":
                    popup(stack.images[stack.idx], app_home())
                redraw = redraw or result == "draw"
        if redraw:
            counter, buttons, top, hover = draw(stack, mouse)
        elif mouse and (now := target(buttons, top, *mouse)) != hover:
            hover = now   # redraw just the buttons and pointer
            os.write(1, render_footer(counter, buttons, top, hover).encode())


def parse_args(argv):
    """("send", FIFO, IMAGE), ("view", FIFO or None, [IMAGE...]), or None."""
    args = argv[1:]
    if args[:1] == ["--send"]:
        return ("send", args[1], args[2]) if len(args) == 3 else None
    fifo, images = None, []
    rest = iter(args)
    for a in rest:
        if a == "--fifo":
            fifo = next(rest, None)
            if fifo is None:
                return None
        elif a.startswith("--"):
            return None
        else:
            images.append(a)
    return ("view", fifo, images) if images else None


def on_hangup(signum, frame):
    raise SystemExit(128 + signum)   # unwind through view's cleanup


def send_command(fifo, image):
    """--send: send's result as the exit code, ERROR for any other error."""
    try:
        return send(fifo, image)
    except OSError as e:   # not NO_VIEWER, which opens a pane
        print(f"image-view: {e}", file=sys.stderr)
        return ERROR


def view(fifo, images):
    """Run the viewer on images, listening on fifo if given."""
    stack = Stack(images)
    if not stack.images:
        sys.exit("image-view: no such file: " + images[0])
    try:
        if fifo and hand_over(fifo, stack.images):
            return
        fds = open_fifo(fifo) if fifo else None
    except OSError as e:
        sys.exit(f"image-view: {e}")
    signal.signal(signal.SIGHUP, on_hangup)    # pane closed
    signal.signal(signal.SIGTERM, on_hangup)
    saved = termios.tcgetattr(0)
    try:
        tty.setcbreak(0)
        os.write(1, ENTER.encode())
        run(stack, fds[0] if fds else None)
    except KeyboardInterrupt:
        pass
    finally:
        signal.signal(signal.SIGHUP, signal.SIG_IGN)
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        if fds:
            close_fifo(fifo, *fds)
        try:   # pane may be gone (SIGHUP)
            os.write(1, (DELETE_IMAGES + LEAVE).encode())
            termios.tcsetattr(0, termios.TCSADRAIN, saved)
        except (OSError, termios.error):
            pass


def main(argv):
    args = parse_args(argv)
    if args is None:
        print(USAGE, file=sys.stderr)
        sys.exit(2)
    if args[0] == "send":
        sys.exit(send_command(*args[1:]))
    view(*args[1:])


if __name__ == "__main__":
    main(sys.argv)

# terminal_settings

| File | Install to |
|---|---|
| `ghostty/config.ghostty` | `~/Library/Application Support/com.mitchellh.ghostty/config.ghostty` |
| `windows-terminal/Fragments/terminal_settings/ghostty-palette.json` | `%LOCALAPPDATA%\Microsoft\Windows Terminal\Fragments\terminal_settings\ghostty-palette.json` |
| `windows-terminal/settings-snippet.jsonc` | merge into `%LOCALAPPDATA%\Packages\Microsoft.WindowsTerminal_8wekyb3d8bbwe\LocalState\settings.json` |
| `herdr/config.toml` | macOS: `~/.config/herdr/config.toml` · Windows: `%APPDATA%\herdr\config.toml` |
| `herdr/scripts/reconnect-machines.sh` | `~/.config/herdr/scripts/reconnect-machines.sh` (popup bound to `prefix+m` or `alt+shift+m`, `cmd+shift+m` on macOS) |
| `herdr/scripts/split-pane.sh` | `~/.config/herdr/scripts/split-pane.sh` (new pane on `prefix+n` or `alt+shift+n`, `cmd+shift+n` on macOS; first split right, later ones stacked on the right) |
| `herdr/scripts/annotate-pane.sh` | `~/.config/herdr/scripts/annotate-pane.sh` (review pane on `prefix+o` / `prefix+shift+o`, also on `alt+shift+o` (newest reply) / `alt+shift+0` (picker), `cmd+shift+o` / `cmd+shift+0` on macOS; placed like `split-pane.sh`) |
| `herdr/scripts/herdr-shim.sh` | `~/.config/herdr/scripts/herdr-shim.sh` (used by `annotate-pane.sh`) |
| `codex/config-snippet.toml` | merge into `~/.codex/config.toml` (Windows: `%USERPROFILE%\.codex\config.toml`) |
| `claude/statusline-command.sh` | `~/.claude/statusline-command.sh` |
| `claude/cost-refresh.py` | `~/.claude/cost-refresh.py` (same directory as the status line script) |
| `claude/pricing.json` | `~/.claude/pricing.json` (same directory; update when API prices change) |
| `claude/skills/fresh/` | `~/.claude/skills/fresh/` (copy the whole folder, hidden `.claude-plugin/` too; `/fresh` saves a handoff to `~/.handoffs/<project>/`, clears and carries on) |
| `bash/.bash_profile` | `~/.bash_profile` |
| `bash/.bashrc` | `~/.bashrc` (just sources `~/.bash_profile`) |
| `bash/.bash_aliases` | `~/.bash_aliases` |
| `bash/.bash_functions` | `~/.bash_functions` |
| `bash/.bash_exports` | `~/.bash_exports` (defines the colors the prompt uses) |
| `bash/.bash_prompt` | `~/.bash_prompt` |
| `bash/.inputrc` | `~/.inputrc` |
| `vim/.vimrc` | `~/.vimrc` |

Restart Windows Terminal after adding the fragment.

## herdr

The herdr prefix is `ctrl+space`. macOS binds that to "Select the previous input source" by default and swallows it before it reaches the terminal, so turn it off in System Settings → Keyboard → Keyboard Shortcuts… → Input Sources.

## herdr-app: pasted images

Images pasted into an agent with `cmd-v` show in a "Pasted" section under Agents in the sidebar, newest first; click one for a full-size view. An image goes away when you click the × that shows on hover, after the agent's third prompt since the paste or when the agent ends, and at most 20 are kept. They're saved in `~/.config/herdr-app/pasted-images/`. macOS only (`osascript`, `sips`); needs `jq`.

Copy the folders in `herdr-app/mods/` to `~/.config/herdr-app/mods/` and `paste-catch.sh` and `prompt-count.sh` from `herdr-app/scripts/` to `~/.config/herdr-app/scripts/`. Copy each `mod.json` before its `main.js`; otherwise the app docks the mod into the shown layout. Then add to `keys.json` under `"terminal"`:

```json
"cmd-v": "paste-catch.paste"
```

and to the shown layout (a copy of `layouts/main.json`) a block after `agents` in `sidebar-lists`, and one last in `work`:

```json
{ "id": "pasted", "type": "block", "content": { "mod": "pasted" }, "size": { "px": 0 } }
{ "id": "paste-catch", "type": "block", "content": { "mod": "paste-catch" }, "size": { "px": 0 } }
```

`cmd-v` pastes only in layouts that have the `paste-catch` block. To undo, set `"cmd-v": "terminal.paste"`.

Tests: `python -m unittest discover -s herdr-app/scripts/tests -p 'test_*.py'` (needs Pillow) and `node --test herdr-app/scripts/tests/*.test.mjs`.

## herdr-app: image side pane

`show-image.sh IMAGE`, run in a herdr-app terminal, shows the image in a pane beside it and keeps focus where it was; Claude uses it for plots. Each tab gets one viewer, and later images join it. In the viewer, ←/→ or a click on the ❮ ❯ buttons flips, `x` or the `x remove` button drops the shown image and `q` closes it; a hovered button's outline lights up. A click on the image opens it full size in the same popup as the pasted images (the `image-pop` mod, through a copy in `~/.config/herdr-app/popup-image/`). The file name goes in the pane title. Needs `chafa`, `jq` and `python3`.

Copy `show-image.sh` and `image-view.py` from `herdr-app/scripts/` to `~/.config/herdr-app/scripts/`, and the `image-pop` folder from `herdr-app/mods/` to `~/.config/herdr-app/mods/` (its `mod.json` first).

Tests: `python -m unittest discover -s herdr-app/scripts/tests -p 'test_image_view.py'` (the pty tests need `chafa`).

## Bash

Based on [mac-settings](https://github.com/kevinyswong/mac-settings) dotfiles, including the Solarized git-aware prompt.

Copy the files in `bash/` to your home directory and open a new shell. First move any installer blocks from your old `~/.bash_profile` into the new one, except conda's. The prompt shows `user@host` in magenta locally and violet over SSH.

The same files work on macOS and Linux. On macOS, Homebrew is loaded from `/opt/homebrew` (Apple Silicon).

`cat`, `PAGER` and `MANPAGER` use [bat](https://github.com/sharkdp/bat) if it's installed (`brew install bat` or `apt install bat`; Debian and Ubuntu name it `batcat`, which is picked up too), otherwise `cat` and `less`. Git always uses `less`.

Don't run `conda init bash`: the code inserted here adds about 0.5s to every new shell. Instead, `~/.bash_profile` finds conda in the usual places (add yours to the list if it lives elsewhere) and activates `base` directly. `conda activate` and `conda deactivate` work as usual. If shells get slow again, check `$CONDA_PREFIX/etc/conda/activate.d/`; conda's compiler packages, for example, add about 0.5s.

## Claude Code status line

Add to `~/.claude/settings.json`:

```json
"statusLine": { "type": "command", "command": "bash ~/.claude/statusline-command.sh" }
```

If `CLAUDE_CONFIG_DIR` is set, use it instead of `~/.claude` here and in the table. Needs `jq` and `git`; the cost segment also needs `python3`.

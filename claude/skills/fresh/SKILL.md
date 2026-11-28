---
name: fresh
description: Save a handoff, clear the conversation, and carry on from the handoff in a fresh context. /fresh resume picks up after a clear.
disable-model-invocation: true
argument-hint: "[note] | resume [note]"
---

If the argument is `resume`, or starts with `resume` and a space, follow **Resume**; any text after `resume` is an instruction for the resumed session and wins where it differs from the handoff. Otherwise follow **Save**; any argument is an extra instruction for this save, such as what to stress or what the next session should do first.

## Save

1. Handoff path: `HANDOFF.md` at the top level of the git repo (`git -C "<dir>" rev-parse --show-toplevel`, `<dir>` being the session's primary working directory, where Claude was started, not the shell's current directory), or in that directory outside git.
2. Background agents and shell commands keep running through `/clear`. For each one still running, decide:
   - **Keeps running** if it needs nothing more from this conversation and writes its result to a file, log or commit. Record in the handoff what it is, where its result lands, how to tell it finished, and what to do with it.
   - **Stops** otherwise, e.g. a subagent whose only output is the report it returns. Wait for it, or tell it to finish its current item, write its progress to a named file and stop. Record what stopped and where its progress is.

   Launch nothing new.
3. The handoff is how the next session, which starts with no memory of this one, gets the context to carry on. Write it for a reader who has only this file. If the file exists, read all of it, then rewrite the whole file:
   - The first line is `# Handoff (updated YYYY-MM-DD)`, with the date of this save. The second is `Saved by session ${CLAUDE_SESSION_ID}; transcript <path>`, the path that `ls ~/.claude/projects/*/${CLAUDE_SESSION_ID}.jsonl` prints.
   - `## Next session: start here`: state (branch, last commit, uncommitted changes); what this session finished; the exact next step and how to tell it worked; anything waiting on the user, with questions quoted word for word; the files and commands the next step needs. Include unfinished todo items.
   - Keep only what the current work needs. Cut whatever is finished, out of date or no longer relevant, whole sections included.
   - When the file covers several separate projects, give each one still going a short section that names the session that last worked on it. Leave the ones this session didn't touch as they are, unless you know they're done.
   - Keep it short. No secrets.
4. In a git repo, run these from the top level (`git -C "<top>" ...`, with `<top>` the top level found in step 1). If `git ls-files --error-unmatch HANDOFF.md` fails (untracked) and `git check-ignore -q HANDOFF.md` fails (not ignored), create the directory of the file `git -C "<top>" rev-parse --path-format=absolute --git-path info/exclude` prints if it's missing, then append `/HANDOFF.md` to that file. Say that you did. Never touch `.gitignore`.
5. Only after `HANDOFF.md` is written, run the ready check:

   ```
   [ -n "$HC_TERMINAL_ID" ] && command -v hc >/dev/null && command -v jq >/dev/null && hc get "$HC_TERMINAL_ID" --json | jq -e '.status.state' >/dev/null
   ```

   If it succeeds, make the last tool call of the turn, a plain Bash call ending in `&` (not the Bash tool's background option):

   ```
   nohup bash "<base dir>/fresh-clear.sh" "$HC_TERMINAL_ID" > "${TMPDIR:-/tmp}/fresh-$HC_TERMINAL_ID.log" 2>&1 &
   ```

   `<base dir>` is the base directory of this skill. Then end the turn with one line: `Handoff saved to <path>; clearing and picking up from it.` Make no tool calls after the launch; a permission prompt would hold the clear. If the launch is refused or fails, end with the step 6 line instead.
6. If the ready check fails, end with: `Handoff saved to <path>. Type /clear, then /fresh resume.`

## Resume

1. Read `HANDOFF.md` (same path rule, `<top>` from the session's primary working directory). If it's missing, say so and stop. Act on the `## Next session: start here` section; other sections are background. The second line names the session that wrote it; search that transcript only when the handoff leaves out something you need.
2. Run `git status --short`, `git branch --show-current` and `git log --oneline -20`. If the branch differs from the handoff, or its last commit isn't in the log, say what differs and ask before acting. A later commit is not a reason to stop. For other differences, say what differs before doing anything else.
3. If the handoff says it's waiting on the user, ask that, quoting it, and stop, unless the text after `resume` answers it.
4. Otherwise, name the next step in one line and do it. Don't redo work the handoff marks done.

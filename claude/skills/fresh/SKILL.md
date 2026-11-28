---
name: fresh
description: Save a handoff, clear the conversation, and carry on from the handoff in a fresh context. /fresh resume picks up after a clear.
disable-model-invocation: true
argument-hint: "[note] | resume [note]"
---

If the argument is `resume`, or starts with `resume` and a space, follow **Resume**; any text after `resume` is an instruction for the resumed session and wins where it differs from the handoff. Otherwise follow **Save**; any argument is an extra instruction for this save, such as what to stress or what the next session should do first.

`/fresh` is `/compact` that leaves a trail. The next session starts with no memory of this one, yet must carry on as if it were the same conversation: what the user is after and why, what just happened, and what the user last said. The user is waiting, so be quick: few tool calls, and write the handoff once.

## Handoff folder

`~/.handoffs/<project>/` holds `current.md` (the newest handoff), `archive/` (older handoffs, never edited) and `trail.md` (one line per save and pickup). `fresh.sh` in this skill's base directory manages them; run it from the session's primary working directory.

## Save

1. Background agents and shell commands keep running through `/clear`. Let one keep running only if it needs nothing more from this conversation and writes its result to a file, log or commit; note what it is, where its result lands and what to do with it. Stop the rest, or have them write their progress to a named file first. Launch nothing new.
2. Save in one shell call, with the handoff body on stdin:

   ```
   bash <base directory>/fresh.sh save ${CLAUDE_SESSION_ID} <<'EOF'
   Note: <the argument to /fresh, or none>

   ## Where we are
   …
   EOF
   ```

   The script archives the old `current.md`, writes the header (time, session, transcript, project, git), copies each section whose body is just `keep` from the old handoff, and logs the save in `trail.md`. Write for a reader who has only this file, under 60 lines, with no secrets. The sections, in this order:
   - `## Where we are`: a few plain sentences: what the user is after and why, in their words where possible; what this session did; what was going on right before `/fresh`.
   - `## Latest messages`: the user's last five or so messages word for word, oldest first, plus any earlier one still unanswered, marked `(not answered)`. Cut long ones with `[…]`. A pasted image shows as `[Image #N]`; add a few words on what it showed. The rest is in the transcript.
   - `## Next step`: tied to the user's latest request, quoting it, and how to tell it worked.
   - `## Open questions`: each with why it matters and the date raised. Drop any no longer live.
   - `## Files`: up to five worth re-reading, each with why.
   - `## Running in the background`: from step 1, or none.
   - `## Other work`: one line for each other piece of work still going, with the archive file that holds its detail.

   Always write the first three. Write `keep` for a later one only if this session read the old handoff and every line of that section is still true; otherwise write it whole, carrying forward only what the work still needs. A section is kept or rewritten whole, never added to. If the script warns, fix what it names.
3. Add any message the user sent during the save to `## Latest messages`, marked `(sent during the save; not answered)`.
4. If the tool `mcp__fresh__clear` is in your tool list, call it as the last tool call of the turn; it runs `/clear`, then `/fresh resume`, once the turn ends. End with one line: `Handoff saved to <folder>/current.md; clearing and picking up from it.` If the tool is missing or fails, end with: `Handoff saved to <folder>/current.md. Type /clear, then /fresh resume.`

## Resume

1. In one shell call, run `bash <base directory>/fresh.sh resume ${CLAUDE_SESSION_ID}`. It prints `current.md`, logs the pickup in `trail.md`, and shows the git branch, status and last ten commits. If there's no handoff, say so and stop. If the branch differs from the handoff, or its last commit isn't in the log, say so and ask before acting.
2. Reply now, before reading anything else, unless you can't say what the user is after and why; then read their messages in the writer's transcript first. Reply with:
   - a few lines on what we're doing and why, and where it stands;
   - an answer to each unanswered message, reading a file only when an answer needs it;
   - the open questions;
   - the next step you propose.

   Then wait for the user's go-ahead, unless the text after `resume` says to carry on.

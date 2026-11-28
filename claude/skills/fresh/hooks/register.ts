import type { Register } from 'claude-code'

const TOOL = 'mcp__fresh__clear'

// The /fresh skill's last tool call: /clear, then /fresh resume, once the turn ends.
export const register: Register = on => {
  on('session.start', async ($, e, next) => {
    await $.tool.register({
      name: 'clear',
      description:
        'Last step of /fresh, after the handoff is written: once this turn ends, runs /clear, then /fresh resume. Make no tool calls after it.',
      inputSchema: { type: 'object', properties: {} },
      isDeferred: false,
    })

    return next(e)
  })

  on('tool.run', { tool: TOOL }, $ => {
    // A timer, since a hook the turn waits on can't run a command.
    $.clock.after(0, async () => {
      try {
        await $.command.run({ command: 'clear', args: '' })
      } catch (err) {
        $.ui.toast(`fresh: /clear failed (${String(err)}). Type /clear, then /fresh resume.`)
        return
      }
      try {
        await $.command.run({ command: 'fresh', args: 'resume' })
      } catch (err) {
        $.ui.toast(`fresh: /fresh resume failed (${String(err)}). Type /fresh resume.`)
      }
    })

    return { result: 'Queued: /clear, then /fresh resume, once this turn ends.' }
  })
}

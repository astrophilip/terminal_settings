import { expect, mock, test } from 'claude-code/testing'

const TOOL = 'mcp__fresh__clear'

test('the tool runs /clear, then /fresh resume, after the hook returns', async ($, on) => {
  const clock = mock.clock(on)
  const ran: string[] = []
  on('tool.register', () => ({ value: { tool: TOOL } }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('command.run', (_, e) => {
    ran.push(`/${e.command} ${e.args}`.trim())
    return { text: '' }
  })

  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  const out = await $.tool.run({ tool: TOOL, tool_use_id: 't1' })

  expect(out.deny).toBeUndefined()
  expect(ran).toEqual([])
  await clock.settle()
  expect(ran).toEqual(['/clear', '/fresh resume'])
})

test('a failed /clear runs no /fresh resume and says so', async ($, on) => {
  const clock = mock.clock(on)
  const ran: string[] = []
  const toasts: string[] = []
  on('tool.register', () => ({ value: { tool: TOOL } }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('command.run', (_, e) => {
    ran.push(e.command)
    throw new Error('refused')
  })
  on('ui.toast', (_, e) => {
    toasts.push(e.text)
    return { value: undefined }
  })

  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await $.tool.run({ tool: TOOL, tool_use_id: 't1' })
  await clock.settle()

  expect(ran).toEqual(['clear'])
  expect(toasts.length).toBe(1)
})

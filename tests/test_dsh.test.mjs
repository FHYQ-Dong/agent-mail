import { test, expect } from 'bun:test'
import { install } from '../plugins/deepseek/bridge.mjs'

function probe(budget) {
  const sends = [], handlers = new Map()
  let deliver, active, registered
  const ctx = {
    agents: { get: () => active },
    on: (name, fn) => handlers.set(name, fn),
    tools: { register: tool => { registered = tool } }
  }
  function open() {
    const agent = { id: 'a', session: { id: 'a' }, send: (...args) => sends.push(args) }
    active = agent
    handlers.get('agent/created')({agent})
    return agent
  }
  install(ctx, 'a', 'fake', x => x, x => x, budget, (_db, _sid, fn) => {
    deliver = fn
    return { close() {}, ready: Promise.resolve(), call: async () => ({ok:true}) }
  })
  open()
  return {
    sends, reopen: () => {
      handlers.get('agent/disposed')({agent:active})
      open()
    },
    push: () => deliver('test'),
    check: () => registered.execute({operation:'list_sessions',arguments_json:'{}'}, {agent:active})
  }
}

test('a new binding in the same plugin cannot reset the limit', () => {
  const p = probe(1)
  expect(p.push()).toBe(true)
  p.reopen()
  expect(p.push()).toBe(false)
  expect(p.sends).toHaveLength(1)
  expect(p.sends[0].slice(1)).toEqual(['next-turn', true])
})
test('zero wakes preserves manual tool access', async () => {
  const p = probe(0)
  expect(p.push()).toBe(false)
  expect(p.sends).toHaveLength(0)
  expect(await p.check()).toBe('{"ok":true}')
})
test('negative and invalid limits fail closed', () => {
  for (const value of [-1, 2.5, NaN, Infinity]) expect(() => probe(value)).toThrow()
})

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

function host(options = {autoBind:true}, budget = 8) {
  const live = new Map(), channels = [], events = new Map(), sends = [], resumes = []
  const registry = {archivedSessionIds: []}
  let tool, resume
  const ctx = {
    agents: {get: id => live.get(id), list: () => [...live.values()]},
    tools: {register(t) { tool = t }},
    get: key => key === 'workspaceRegistry' ? registry : undefined,
    on(key, fn) { events.set(key, [...(events.get(key) ?? []), fn]) },
    inject(keys, fn) {
      fn({
        on: ctx.on,
        sessionQuery: {async observeSession(id) {
          return {header: {id, cwd: '/lab', origin: id === 'child' ? 'subagent' : undefined},
            [Symbol.dispose]() {}}
        }},
        sessionController: {async resolveAgent(id) {
          resumes.push(id)
          return resume ? resume(id) : {agent: open(id)}
        }}
      })
    }
  }
  function emit(key, value) {
    for (const fn of events.get(key) ?? []) fn(value)
  }
  function open(id, origin) {
    const agent = {id, session:{id, header:{origin}}, send: m => sends.push([id, m])}
    live.set(id, agent)
    emit('agent/created', {agent})
    return agent
  }
  function close(agent) {
    if (live.get(agent.id) === agent) live.delete(agent.id)
    emit('agent/disposed', {agent})
  }
  function launch(db, id, push) {
    const channel = {id, push, ready:Promise.resolve(), closed:false,
      close() { this.closed = true }, call: async () => id}
    channels.push(channel)
    return channel
  }
  const initial = open('initial')
  install(ctx, undefined, 'db', t => t, m => m, budget, launch, options)
  return {open, close, initial, sends, channels, resumes,
    call: agent => tool.execute({operation:'inbox', arguments_json:'{}'}, {agent}),
    archive(ids) { registry.archivedSessionIds = ids; emit('domain/changed', {domain:'workspace'}) },
    setResume(fn) { resume = fn },
    stop() { emit('dispose') }}
}

test('automatic binding covers existing and new agents and isolates tool calls', async () => {
  const h = host()
  const second = h.open('second')
  const child = h.open('child', 'subagent')
  expect(h.channels.map(c => c.id)).toEqual(['initial', 'second'])
  expect(await Promise.all([h.call(second), h.call(h.initial)])).toEqual(['"second"', '"initial"'])
  await expect(h.call(child)).rejects.toThrow()
  h.channels[1].push('incoming')
  expect(h.sends.map(([id]) => id)).toEqual(['second'])
  h.stop()
  h.open('late')
  expect(h.channels).toHaveLength(2)
  expect(h.channels.every(c => c.closed)).toBe(true)
  expect(h.channels[1].push('late')).toBe(false)
})

test('replaced agent cannot consume traffic or close the new channel', async () => {
  const h = host()
  const pending = h.call(h.initial)
  const replacement = h.open('initial')
  h.close(h.initial)
  await expect(pending).rejects.toThrow('Session changed')
  expect(h.channels[0].closed).toBe(true)
  expect(h.channels[0].push('late')).toBe(false)
  expect(h.channels[1].push('current')).toBe(true)
  expect(await h.call(replacement)).toBe('"initial"')
})

test('late tool results never transfer to a replacement session', async () => {
  const h = host()
  const gate = Promise.withResolvers()
  h.channels[0].call = () => gate.promise
  const pending = h.call(h.initial)
  await Promise.resolve()
  h.close(h.initial)
  gate.resolve({body:'private'})
  await expect(pending).rejects.toThrow('same request_id')
})

test('archive stops notifications and restore rebinds without resetting shared budget', () => {
  const h = host({autoBind:true}, 1)
  h.archive(['initial'])
  expect(h.channels[0].closed).toBe(true)
  expect(h.channels[0].push('stale')).toBe(false)
  h.archive([])
  expect(h.channels[1].push('first')).toBe(true)
  h.open('another')
  expect(h.channels[2].push('second')).toBe(false)
})

test('only explicitly listed ordinary sessions restore, and only upon notification', async () => {
  const h = host({wakeSessions:['cold','cold','child']})
  await Promise.resolve()
  expect(h.channels.map(c => c.id)).toEqual(['cold'])
  expect(h.resumes).toEqual([])
  await expect(h.call(h.initial)).rejects.toThrow()
  expect(await h.channels[0].push('msg')).toBe(true)
  expect(h.resumes).toEqual(['cold'])
  expect(h.channels).toHaveLength(1)
  expect(h.sends[0][0]).toBe('cold')
})

test('a late restore cannot dispatch after plugin disposal or archive', async () => {
  for (const stop of [h => h.stop(), h => h.archive(['cold'])]) {
    const h = host({wakeSessions:['cold']})
    await Promise.resolve()
    const gate = Promise.withResolvers()
    h.setResume(() => gate.promise)
    const pending = h.channels[0].push('late')
    stop(h)
    gate.resolve({agent:h.open('cold')})
    expect(await pending).toBe(false)
    expect(h.sends).toHaveLength(0)
  }
})

test('zero budget and invalid cold binding never create listeners', async () => {
  const h = host({wakeSessions:['cold']}, 0)
  await Promise.resolve()
  expect(h.channels).toHaveLength(0)
  for (const config of [{}, {autoBind:'true'}, {wakeSessions:'a'}, {wakeSessions:['']},
    {wakeSessions:['a\nb']}]) expect(() => host(config)).toThrow()
})

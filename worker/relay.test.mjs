import {test, expect, beforeEach, afterEach} from 'bun:test'
import {mkdtempSync, unlinkSync, rmdirSync} from 'node:fs'
import {tmpdir} from 'node:os'
import {join} from 'node:path'
import {local} from './local.mjs'
import {PAGE, MAX_PACKET, schema, queue} from './relay.mjs'
import {Database} from 'bun:sqlite'

test('pairing slots isolate tenants, pin both payloads and enforce lifetime and capacity', () => {
  const db = new Database(':memory:')
  try {
    const sql = (query, ...args) => db.query(query).all(...args)
    schema(sql)
    const step = (operation, now, payload=null, owner=null, slot='s', tenant='a') =>
      queue(sql, tenant, {action:'handoff',operation,owner,slot,payload}, now)
    expect(step('offer', 0, null, 'admin').status).toBe(201)
    expect(step('check', 1, null, 'other').status).toBe(404)
    expect(step('collect', 1, null, null, 's', 'b').status).toBe(404)
    expect(step('publish', 1, '{}', 'admin').status).toBe(409)
    expect(step('request', 2, '{"id":1}').status).toBe(200)
    expect(step('request', 3, '{"id":2}').status).toBe(409)
    expect(step('check', 3, null, 'admin').data.card.id).toBe(1)
    expect(step('publish', 4, '{"id":3}', 'admin').status).toBe(200)
    expect(step('publish', 5, '{}', 'admin').status).toBe(409)
    for (let i = 1; i <= 7; i++) expect(step('offer', 6, null, 'admin', String(i)).status).toBe(201)
    expect(step('offer', 7, null, 'admin', 'extra').status).toBe(429)
    expect(step('collect', 299999).data.envelope.id).toBe(3)
    expect(step('collect', 300000).status).toBe(404)
    expect(step('offer', 300000, null, 'admin', 'extra').status).toBe(201)
    expect(step('close', 300001, null, 'admin', 'extra').status).toBe(200)
    expect(step('collect', 300002, null, null, 'extra').status).toBe(404)
  } finally { db.close() }
})

test('unclaimed credentials expire without extending on PUT retries', () => {
  const db = new Database(':memory:')
  try {
    const sql = (query, ...args) => db.query(query).all(...args)
    schema(sql)
    const target = 'a'.repeat(32)
    const digest = 'b'.repeat(64)
    const register = {action:'enroll', target, digest}
    const activate = {action:'activate', device:target, credential:digest}
    expect(queue(sql, 'a', register, 0).status).toBe(201)
    expect(queue(sql, 'a', register, 599999).status).toBe(200)
    expect(queue(sql, 'a', activate, 600000).status).toBe(401)
    expect(queue(sql, 'a', {...register, digest:'c'.repeat(64)}, 600001).status).toBe(201)
    expect(queue(sql, 'a', activate, 600002).status).toBe(401)
    const fresh = {...activate,credential:'c'.repeat(64)}
    expect(queue(sql, 'a', fresh, 1200000).status).toBe(200)
    expect(queue(sql, 'a', {...fresh,action:'list'}, 2000000).status).toBe(200)
  } finally { db.close() }
})

const device = i => i.toString(16).padStart(32, '0')
const tokens = [null, ...Array.from({length:5}, () => crypto.randomUUID())]
const secret = JSON.stringify(Object.fromEntries([1,2,3,4,5].map(i =>
  [tokens[i], {tenant:i <= 2 ? 'a':'b', device:device(i===5?2:i)}])))
const envelope = (to=2) => ({to:device(to), id:crypto.randomUUID(), packet:btoa(crypto.randomUUID())})
let server
beforeEach(() => { server = local(secret) })
afterEach(() => server.close())
function req(i, method='GET', path='/v1/messages', data) {
  return server.fetch(new Request('http://127.0.0.1'+path,{
    method, headers:{'Content-Type':'application/json',Authorization:'Bearer '+tokens[i]},
    body: data && JSON.stringify(data)
  }))
}
const send = (i, msg) => req(i, 'POST','/v1/messages',msg)
const list = async i => (await (await req(i)).json()).messages
const ack = (i,id) => req(i, 'DELETE','/v1/messages/'+id)

test('credentials and tenant are server controlled',async()=>{
  expect((await req(0)).status).toBe(401)
  expect((await req(1,'GET','/v1/messages?tenant=b')).status).toBe(400)
  expect(await (await req(1,'GET','/v1/me')).json()).toEqual({tenant:'a',device:device(1)})
  expect((await send(1,envelope(3))).status).toBe(404)
  for(const key of ['from','tenant','body']) expect((await send(1,{...envelope(),[key]:'forged'})).status).toBe(400)
  expect(await list(3)).toEqual([])
})
test('same device and delivery IDs across tenants have disjoint queues',async()=>{
  const m=envelope()
  expect((await send(1,m)).status).toBe(201)
  expect((await ack(5,m.id)).status).toBe(404)
  expect(await list(5)).toEqual([])
  expect((await send(3,m)).status).toBe(201)
  expect(await list(5)).toEqual([{from:device(3),...m}])
  expect((await ack(5,m.id)).status).toBe(200)
  expect(await list(2)).toEqual([{from:device(1),...m}])
})
test('concurrent retries and replay after ACK remain idempotent',async()=>{
  const m=envelope()
  const replies=await Promise.all(Array.from({length:12},()=>send(1,m)))
  expect(replies.filter(r=>r.status===201)).toHaveLength(1)
  expect(replies.filter(r=>r.status===200)).toHaveLength(11)
  expect((await send(2,m)).status).toBe(409)
  expect((await ack(1,m.id)).status).toBe(404)
  expect((await ack(2,m.id)).status).toBe(200)
  expect((await ack(2,m.id)).status).toBe(200)
  expect((await (await send(1,m)).json()).acknowledged).toBe(true)
  expect((await send(1,{...m,packet:'YWJj'})).status).toBe(409)
  expect(await list(2)).toEqual([])
})
test('SQLite restart before and after ACK',async()=>{
  server.close()
  const dir=mkdtempSync(join(tmpdir(),'mail-relay-'))
  const file=join(dir,'queue.db')
  try {
    server=local(secret,file)
    const m=envelope()
    await send(1,m)
    server.close()
    server=local(secret,file)
    expect(await list(2)).toEqual([{...m,from:device(1)}])
    await ack(2,m.id)
    server.close()
    server=local(secret,file)
    expect((await send(1,m)).status).toBe(200)
    expect(await list(2)).toEqual([])
  } finally {
    server.close()
    server=local(secret)
    unlinkSync(file)
    rmdirSync(dir)
  }
})
test('bounded FIFO queue, pages and repeated reads',async()=>{
  const batch=Array.from({length:256},()=>envelope())
  for(const m of batch)expect((await send(1,m)).status).toBe(201)
  expect((await send(1,envelope())).status).toBe(429)
  const first=await list(2)
  expect(first.map(m=>m.id)).toEqual(batch.slice(0,PAGE).map(m=>m.id))
  expect(await list(2)).toEqual(first)
  await ack(2,first[0].id)
  expect((await send(1,envelope())).status).toBe(201)
  expect((await list(2)).at(-1).id).toBe(batch[PAGE].id)
})
test('strict envelope validation',async()=>{
  for(const delta of [{packet:'='},{packet:''},{packet:'a b c'},{id:'1'},{to:1},{to:'bad'},{packet:'A'.repeat(MAX_PACKET+4)}])
    expect((await send(1,{...envelope(),...delta})).status).toBe(400)
  expect((await send(1,{...envelope(),packet:'A'.repeat(MAX_PACKET)})).status).toBe(201)
})

const sync = (i, values={}) => req(i, 'POST', '/v1/sync',
  {tenant:i <= 2 ? 'a':'b', device:device(i===5?2:i), pull:true, send:[], ack:[], ...values})

test('sync authenticates first, pins both identities and rejects invalid batches before writing', async()=>{
  const one = envelope()
  expect((await sync(0)).status).toBe(401)
  for (const extra of [{tenant:'b'}, {device:device(2)}]) {
    expect((await sync(1,{send:[one],...extra})).status).toBe(403)
  }
  for (const bad of [{send:[one,{...one,from:'forged'}]}, {send:[one,{...one,staticRecipient:true}]},
    {send:Array(PAGE+1).fill(one)}, {ack:Array(PAGE+1).fill(one.id)}, {ack:['bad']},
    {send:[one,null]}, {send:[one,{...one,packet:'='}]}, {credential:'fake'}, {pull:null}]) {
    expect((await sync(1,bad)).status).toBe(400)
  }
  expect(await list(2)).toEqual([])
})

test('32 sends + 32 receives require two HTTP sync calls and no receipt before the second', async()=>{
  const incoming=Array.from({length:PAGE},()=>envelope(1))
  const outgoing=Array.from({length:PAGE},()=>envelope())
  for (const packet of incoming) expect((await send(2,packet)).status).toBe(201)
  let requests=0
  async function call(values){
    requests++
    const result=await sync(1,values)
    expect(result.status).toBe(200)
    return result.json()
  }
  const page=await call({send:outgoing})
  expect(page.sent).toEqual(outgoing.map(({id})=>({id,status:201})))
  expect(page.messages).toEqual(incoming.map(m=>({...m,from:device(2)})))
  expect(await list(1)).toEqual(page.messages)
  expect(await list(2)).toEqual(outgoing.map(m=>({...m,from:device(1)})))
  const receipt=await call({pull:false,ack:incoming.map(m=>m.id)})
  expect(receipt.acked).toEqual(incoming.map(({id})=>({id,status:200})))
  expect(receipt.messages).toEqual([])
  expect(await list(1)).toEqual([])
  expect(requests).toBe(2)
})

test('sync isolates tenant and recipient, allows retries and keeps unrelated deliveries flowing', async()=>{
  const first=envelope(), other=envelope()
  const batch=[first, {...first,packet:btoa('conflict')}, envelope(3), other]
  const result=await (await sync(1,{send:batch})).json()
  expect(result.sent.map(item=>item.status)).toEqual([201,409,404,201])
  expect((await (await sync(1,{send:[first]})).json()).sent[0].status).toBe(200)
  expect((await (await sync(5,{ack:[first.id]})).json()).acked[0].status).toBe(404)
  expect((await (await sync(1,{ack:[first.id]})).json()).acked[0].status).toBe(404)
  expect(await list(2)).toHaveLength(2)
  for(let i=0;i<2;i++){
    const page=await (await sync(2,{ack:[first.id]})).json()
    expect(page.acked[0].status).toBe(200)
    expect(page.messages).toEqual([{...other,from:device(1)}])
  }
})

test('one websocket hint per recipient and none for duplicate uploads', async()=>{
  const send=[envelope(),envelope(),envelope()]
  const touched=[]
  const socket={publish:(topic,msg)=>touched.push([topic, JSON.parse(msg)])}
  for (let i=0;i<2;i++){
    const r=await server.fetch(new Request('http://127.0.0.1/v1/sync',{
      method:'POST', headers:{'Content-Type':'application/json', Authorization:'Bearer '+tokens[1]},
      body:JSON.stringify({tenant:'a',device:device(1),pull:true,send,ack:[]})
    }),socket)
    expect(r.status).toBe(200)
  }
  expect(touched).toEqual([[JSON.stringify(['a',device(2)]),{type:'mail'}]])
})

test('presence is negotiated, isolated and replaced outside the inbox', async () => {
  const exchange = async (i, presence=[]) => server.fetch(new Request('http://127.0.0.1/v1/sync',{
    method:'POST', headers:{'Content-Type':'application/json',Authorization:'Bearer '+tokens[i],
      'X-Agent-Mail-Presence':'1'},
    body:JSON.stringify({tenant:i<=2?'a':'b', device:device(i===5?2:i), pull:true, send:[], ack:[], presence})
  }))
  const one=envelope(), two=envelope()
  expect((await sync(1,{presence:[one]})).status).toBe(400)
  expect((await exchange(1,[{...one,from:device(3)}])).status).toBe(400)
  expect((await exchange(1,[{...one,packet:'A'.repeat(1804)}])).status).toBe(400)
  for (const m of [one,two]) expect((await exchange(1,[m])).status).toBe(200)
  expect((await (await exchange(2)).json()).presence).toEqual([{from:device(1),id:two.id,packet:two.packet}])
  expect((await (await exchange(5)).json()).presence).toEqual([])
  expect((await (await sync(2)).json()).presence).toBeUndefined()
  expect(await list(2)).toEqual([])
})

test('presence expires at 90s and revocation clears both sides', () => {
  const db=new Database(':memory:')
  try {
    const sql=(q,...a)=>db.query(q).all(...a)
    schema(sql)
    const run=(i,now,updates=[])=>queue(sql,'a',{device:device(i),action:'sync',pull:true,
      send:[],ack:[],aware:true,presence:updates.map(m=>({...m,staticRecipient:true}))},now).data.presence
    run(1,1,[envelope()])
    expect(run(2,90000)).toHaveLength(1)
    expect(run(2,90001)).toEqual([])
    run(1,90002,[envelope()])
    run(2,90003,[envelope(1)])
    queue(sql,'a',{action:'revoke',target:device(2)},90004)
    expect(sql('SELECT * FROM presence')).toEqual([])
  } finally { db.close() }
})

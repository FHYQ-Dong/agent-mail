import { strict as assert } from 'node:assert'
import { spawn } from 'node:child_process'
import { createInterface } from 'node:readline'
import { install } from '../plugins/deepseek/bridge.mjs'

const db = process.argv[2]
const cc = spawn('agent-mail-channel', [db, '--title', 'test-cc'], {
  env: {...process.env, CLAUDE_CODE_SESSION_ID:'unit-cc'}, stdio:['pipe','pipe','inherit'], windowsHide:true
})
let counter=0, incoming, notify
const requests = new Map()
const reply = new Promise(resolve=>{notify=resolve})
createInterface({input:cc.stdout}).on('line',line=>{
  const frame=JSON.parse(line)
  if(frame.method==='notifications/claude/channel')return notify(frame.params)
  requests.get(frame.id)?.(frame)
  requests.delete(frame.id)
})
function write(msg){cc.stdin.write(JSON.stringify({jsonrpc:'2.0',...msg})+'\n')}
function rpc(method,params) {
  const id=++counter
  return new Promise(resolve=>{requests.set(id,resolve); write({id,method,params})})
}
async function call(name,args) {
  const {result}=await rpc('tools/call',{name,arguments:args})
  assert.ok(!result.isError)
  return result.structuredContent??JSON.parse(result.content[0].text)
}
const handlers = new Map()
const arrival = new Promise(resolve=>{incoming=resolve})
const agent = {id:'unit-dsh',session:{id:'unit-dsh'}, send:(message,target,wake)=>incoming({message,target,wake})}
let tool
const ctx = { agents: {get:id=>id===agent.id?agent:null}, on:(ev,fn)=>handlers.set(ev,fn),
              tools:{register:t=>{tool=t}} }
const run = async (operation,args={})=>JSON.parse(await tool.execute({
  operation, arguments_json:JSON.stringify(args)
},{agent}))
const timeout=setTimeout(()=>{console.error('Adapter probe timed out');process.exit(1)},45000)
try {
  const hello = await rpc('initialize',{protocolVersion:'2025-06-18',capabilities:{},clientInfo:{name:'test',version:'1'}})
  assert.ok(hello.result.capabilities.experimental['claude/channel'])
  write({method:'notifications/initialized',params:{}})
  install(ctx,agent.id,db,x=>x,x=>x)
  await assert.rejects(tool.execute({operation:'list_sessions',arguments_json:'{}'},{agent:{...agent}}))
  const {mailbox_id:target}=await run('register_session',{title:'dsh-test'})
  const {message_id:mid}=await call('send_message',{target,body:'private question',request_id:'q'})
  const {message,target:boundary,wake}=await arrival
  assert.equal(boundary,'next-turn')
  assert.equal(wake,true)
  assert.equal(message.source.kind,'agent-message')
  assert.ok(message.content[0].text.includes(mid))
  assert.ok(!JSON.stringify(message).includes('private question'))
  assert.equal((await run('read_message',{message_id:mid})).message.body,'private question')
  await run('ack_message',{message_id:mid})
  const sent=await run('reply_message',{message_id:mid,body:'private answer',request_id:'r'})
  const event=await reply
  assert.equal(event.meta.message_id,sent.message_id)
  assert.ok(!JSON.stringify(event).includes('private answer'))
  const answer=await call('read_message',event.meta)
  assert.equal(answer.message.body,'private answer')
  assert.equal(answer.message.reply_to,mid)
  await call('ack_message',event.meta)
  assert.ok((await run('message_history')).messages.every(m=>m.acked_at))
  console.log('PASS: CC wire -> DSH bridge -> CC wire, scoped tools, ID-only wakeups, correlated reply and both acknowledgments')
} finally {
  clearTimeout(timeout)
  handlers.get('dispose')?.()
  cc.stdin.end()
}

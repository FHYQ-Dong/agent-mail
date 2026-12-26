import {test,expect} from 'bun:test'
import {portal} from './portal-fixture.mjs'

const device='1'.repeat(32),challenge='abcdef01'.repeat(8)
const pair='#pair='+device+'.'+challenge
const tenant='abc'
const account={tenant,username:'abc',displayName:'ABC'}

test('restored session still requires explicit approval using the original browser challenge',async()=>{
 let allow=false
 const requests=[]
 const {fields:f,location}=await portal(async(path,options)=>{
  requests.push({path,auth:options.headers.Authorization,body:JSON.parse(options.body)})
  return Response.json(path==='/manage/session'?account:{enabled:false})
 },pair,()=>allow)
 expect(location.hash).toBe('')
 expect(f.account.hidden).toBe(false)
 expect(f.pairCheck.textContent).toBe('ABCD-EF01')
 expect(f.pairDevice.textContent).toBe(device)
 f.device.value='changed'
 await f.approve.onclick()
 expect(requests.map(r=>r.path)).toEqual(['/manage/session','/manage/status','/manage/members'])
 allow=true
 await f.approve.onclick()
 expect(requests.at(-1)).toEqual({path:'/manage/approve',auth:undefined,body:{tenant,device,challenge}})
 expect(f.approve.disabled).toBe(true)
})

test('password session only uses bearer on login and stops on expiration',async()=>{
 const requests=[]
 const {fields:f}=await portal(async(path,options)=>{
  requests.push({path,auth:options.headers.Authorization})
  if(path==='/manage/session'||path==='/manage/approve')return Response.json({},{status:401})
  if(path==='/manage/password-info')return Response.json({salt:'a'.repeat(32)})
  if(path==='/manage/login')return Response.json(account)
  return Response.json({enabled:false})
 },pair)
 f.tenant.value=tenant
 f.password.value='local test passphrase'
 await f.login.onclick()
 expect(requests.at(-2).auth).toMatch(/^Bearer [a-zA-Z0-9_-]{43}$/)
 expect(requests.at(-1)).toEqual({path:'/manage/members',auth:undefined})
 expect(f.owner.value).toBe('')
 await f.approve.onclick()
 expect(requests.at(-1)).toEqual({path:'/manage/approve',auth:undefined})
 expect(f.result.textContent).toContain('过期')
 expect(f.approve.disabled).toBe(true)
 expect(f.account.hidden).toBe(true)
})

test('admin credential and random owner are isolated from signup, issue and revoke',async()=>{
 const requests=[]
 const {fields:f}=await portal(async(path,init)=>{
  const action=path.split('/').pop()
  requests.push([action,init.headers.Authorization,init.body])
  if(action==='session')return Response.json({},{status:401})
  const data={status:{enabled:false},policy:{enabled:true},signup:{...account,owner:'private'},
   members:{devices:[],pending:[]},issue:{code:'single',tenant,device,expires:10000},revoke:{revoked:device}}[action]
  return Response.json(data)
 })
 expect(f.signup.disabled).toBe(true)
 f.operator.value='secret'
 await f.open.onclick()
 expect(f.signup.disabled).toBe(false)
 await f.signupTab.onclick()
 f.signupName.value='abc'
 f.keyOnly.checked=true
 await f.signup.onclick()
 expect(f.newKey.textContent).toBe('private')
 await f.hideKey.onclick()
 expect(f.newKey.textContent).toBe('')
 f.device.value=device
 await f.issue.onclick()
 expect(f.result.textContent).toContain('agent-mail device pair --url https://example.org --tenant '+tenant)
 expect(f.result.textContent).toContain('single')
 await f.revoke.onclick()
 expect(requests.filter(r=>r[1]).map(r=>r.slice(0,2))).toEqual([['policy','Bearer secret']])
 for(const [path,,body] of requests)expect(path+body).not.toMatch(/private|secret|single/)
})

const submit=f=>f.nameForm.onsubmit({preventDefault(){}})
test('device names stay bound to their IDs, permit duplicates and remain plain text',async()=>{
 const another='2'.repeat(32)
 const devices=[{device},{device:another,name:'办公室 💻'}]
 const changes=[]
 const {fields:f}=await portal(async(path,init)=>{
  if(path==='/manage/session')return Response.json(account)
  if(path==='/manage/members')return Response.json({devices,pending:[{device:'3'.repeat(32)}]})
  if(path==='/manage/rename-device'){
   const body=JSON.parse(init.body)
   changes.push({body,auth:init.headers.Authorization})
   devices.find(row=>row.device===body.device).name=body.name
   return Response.json(body)
  }
  return Response.json({})
 })
 const rows=()=>f.deviceList.children
 const title=i=>rows()[i].children[0].children[0].textContent
 expect(f.deviceStatus.textContent).toContain('已登记 2 台 · 待登记 1 台')
 expect(title(0)).toBe('未命名设备')
 expect(title(1)).toBe('办公室 💻')
 expect(rows()[2].children.length).toBe(1)
 rows()[0].children[1].onclick()
 expect(f.editingId.textContent).toBe(device)
 f.deviceName.value='  办公室 💻 '
 await submit(f)
 expect(changes[0]).toEqual({body:{tenant,device,name:'办公室 💻'},auth:undefined})
 expect(title(0)).toBe(title(1))
 rows()[1].children[1].onclick()
 const markup='<img src=x onerror=alert(1)>'
 f.deviceName.value=markup
 await submit(f)
 expect(title(1)).toBe(markup)
 expect(title(0)).toBe('办公室 💻')
 rows()[1].children[1].onclick()
 f.clearName.onclick()
 expect(changes.length).toBe(2)
 await submit(f)
 expect(title(1)).toBe('未命名设备')
 expect(changes[2].body).toEqual({tenant,device:another,name:''})
 await f.logout.onclick()
 expect(rows()).toHaveLength(0)
 expect(f.deviceName.value).toBe('')
 expect(f.editingId.textContent).toBe('')
})

test('editing validates Unicode, keeps the draft on refresh and distinguishes revoke from expiry',async()=>{
 let status=403,requests=0
 const {fields:f}=await portal(async path=>{
  if(path==='/manage/session')return Response.json(account)
  if(path==='/manage/members')return Response.json({devices:[{device,name:'Home'}],pending:[]})
  if(path==='/manage/rename-device'){requests++;return Response.json({},{status})}
  return Response.json({})
 })
 f.deviceList.children[0].children[1].onclick()
 for(const name of ['\u202etest','A\u000bB','💻'.repeat(65)]){
  f.deviceName.value=name
  await submit(f)
  expect(f.nameError.textContent).toContain('64')
 }
 expect(requests).toBe(0)
 f.deviceName.value='💻'.repeat(64)
 await f.members.onclick()
 expect(f.deviceName.value).toBe('💻'.repeat(64))
 await submit(f)
 expect(requests).toBe(1)
 expect(f.deviceEditor.open).toBe(true)
 expect(f.nameError.textContent).toContain('刷新')
 expect(f.account.hidden).toBe(false)
 status=401
 await submit(f)
 expect(f.deviceEditor.open).toBe(false)
 expect(f.account.hidden).toBe(true)
 expect(f.deviceList.children).toHaveLength(0)
 expect(f.result.textContent).toContain('过期')
})

for(const fail of [false,true])test('slow device '+(fail?'error':'response')+' is ignored after logout',async()=>{
 let finish
 const {fields:f}=await portal(async path=>{
  if(path==='/manage/session')return Response.json(account)
  if(path==='/manage/members')return new Promise((resolve,reject)=>{finish=fail?reject:resolve})
  return Response.json({})
 })
 await f.logout.onclick()
 finish(fail?new Error('offline'):Response.json({devices:[{device,name:'Private'}],pending:[]}))
 await new Promise(resolve=>setTimeout(resolve,0))
 expect(f.deviceList.children).toHaveLength(0)
 expect(f.deviceStatus.textContent).toBe('')
 expect(f.result.textContent).toBe('已退出登录')
})

test('a device refresh can expire the active session',async()=>{
 const {fields:f}=await portal(async path=>{
  if(path==='/manage/session')return Response.json(account)
  if(path==='/manage/members')return Response.json({},{status:401})
  return Response.json({})
 })
 expect(f.account.hidden).toBe(true)
 expect(f.result.textContent).toContain('过期')
})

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
 expect(requests.map(r=>r.path)).toEqual(['/manage/session','/manage/status'])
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
 expect(requests.at(-1).auth).toMatch(/^Bearer [a-zA-Z0-9_-]{43}$/)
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
   issue:{code:'single',tenant,device,expires:10000},revoke:{revoked:device}}[action]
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

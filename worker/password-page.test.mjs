import {test,expect} from 'bun:test'
import {portal} from './portal-fixture.mjs'

test('password registration, logout, username login and profile editing keep credentials separate',async()=>{
 const tenant='Mail-测试'
 const password='test passphrase 12345'
 const user={tenant,username:'Mail-测试',displayName:'测试者'}
 let saved,key,registered=0,logouts=0
 const requests=[]
 const {fields:f}=await portal(async(path,init)=>{
  expect(JSON.stringify(init)).not.toContain(password)
  expect(init.credentials).toBe('same-origin')
  const body=JSON.parse(init.body)
  requests.push({path,body,auth:init.headers.Authorization})
  if(path==='/manage/session')return Response.json({},{status:401})
  if(path==='/manage/signup'){
   saved=body
   registered++
   return Response.json(user,{status:201})
  }
  if(path==='/manage/logout'){logouts++;return Response.json({})}
  if(path==='/manage/password-info')return Response.json({salt:saved.salt})
  if(path==='/manage/login'){
   key=init.headers.Authorization.slice(7)
   const check=Buffer.from(await crypto.subtle.digest('SHA-256',new TextEncoder().encode(key))).toString('hex')
   return Response.json(user,{status:check===saved.verifier?200:403})
  }
  if(path==='/manage/profile')return Response.json(body)
  return Response.json({enabled:true})
 })
 await f.signupTab.onclick()
 f.signupName.value=user.username
 f.signupDisplay.value=user.displayName
 f.newPassword.value=password
 await f.signup.onclick()
 expect(registered).toBe(0)
 f.confirmPassword.value=password
 await f.signup.onclick()
 expect(registered).toBe(1)
 expect(f.owner.value).toBe('')
 expect(f.handle.textContent).toBe('@'+tenant)
 expect(f.newPassword.value).toBe('')
 expect(saved.username).toBe(user.username)
 expect(saved.displayName).toBe(user.displayName)
 expect(saved.signIn).toBe(true)
 expect(saved.salt).toMatch(/^[a-f0-9]{32}$/)
 expect(saved.verifier).toMatch(/^[a-f0-9]{64}$/)
 await f.logout.onclick()
 expect(logouts).toBe(1)
 expect(f.account.hidden).toBe(true)
 f.tenant.value='mail-测试'
 f.password.value=password+'!'
 await f.login.onclick()
 expect(f.result.textContent).toContain('有误')
 f.password.value=password
 await f.login.onclick()
 expect(requests.at(-2).body.tenant).toBe('mail-测试')
 expect(requests.at(-1)).toEqual({path:'/manage/members',auth:undefined,body:{tenant}})
 expect(f.result.textContent).toContain('已登录')
 expect(f.result.textContent).not.toContain(key)
 expect(f.password.value).toBe('')
 f.displayName.value='Another'
 await f.saveProfile.onclick()
 expect(requests.at(-1)).toEqual({path:'/manage/profile',auth:undefined,
   body:{tenant,displayName:'Another'}})
 expect(f.greeting.textContent).toBe('Another')
 expect(f.handle.textContent).toBe('@'+tenant)
 await f.logout.onclick()
 await f.members.onclick()
 expect(f.result.textContent).toContain('请先')
})

test('duplicate username registration shows a conflict without signing in',async()=>{
 const {fields:f}=await portal(async path=>{
  if(path==='/manage/session')return Response.json({},{status:401})
  if(path==='/manage/signup')return Response.json({error:'username taken'},{status:409})
  return Response.json({enabled:true})
 })
 await f.signupTab.onclick()
 f.signupName.value='Taken'
 f.keyOnly.checked=true
 await f.signup.onclick()
 expect(f.result.textContent).toContain('已被使用')
 expect(f.signupName.value).toBe('Taken')
 expect(f.account.hidden).toBe(true)
})

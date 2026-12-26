import {test,expect} from 'bun:test'
import {runInNewContext} from 'node:vm'
import {page} from './portal-page.mjs'

test('password registration and login keep the password local and clear the derived credential',async()=>{
 const html=page('test')
 const fields=Object.fromEntries([...html.matchAll(/ id="(\w+)"/g)].map(m=>[m[1],{value:''}]))
 const tenant='web-'+'a'.repeat(32)
 const password='test passphrase 12345'
 let saved, key, registered=0
 const fetch=async(path,init)=>{
  expect(JSON.stringify(init)).not.toContain(password)
  const body=JSON.parse(init.body)
  if(path==='/manage/signup'){
   saved=body
   registered++
   return Response.json({tenant},{status:201})
  }
  if(path==='/manage/password-info')return Response.json({salt:saved.salt})
  if(path==='/manage/members'){
   key=init.headers.Authorization.slice(7)
   const check=Buffer.from(await crypto.subtle.digest('SHA-256',new TextEncoder().encode(key))).toString('hex')
   return Response.json({}, {status:check===saved.verifier?200:403})
  }
  return Response.json({enabled:true})
 }
 runInNewContext(html.match(/<script nonce="test">([\s\S]*)<\/script>/)[1],{
  document:{getElementById:id=>fields[id]},location:{origin:'https://example.org'},fetch,
  confirm:()=>true,crypto,TextEncoder,btoa
 })
 await new Promise(r=>setTimeout(r,0))
 fields.password.value=password
 await fields.signup.onclick()
 expect(registered).toBe(0)
 fields.confirmPassword.value=password
 await fields.signup.onclick()
 expect(registered).toBe(1)
 expect(fields.owner.value).toBe('')
 expect(fields.tenant.value).toBe(tenant)
 expect(fields.password.value).toBe('')
 expect(saved.salt).toMatch(/^[a-f0-9]{32}$/)
 expect(saved.verifier).toMatch(/^[a-f0-9]{64}$/)
 fields.logout.onclick()
 fields.password.value=password+'!'
 await fields.login.onclick()
 expect(fields.result.textContent).toContain('有误')
 fields.password.value=password
 await fields.login.onclick()
 expect(fields.result.textContent).toContain('已登录')
 expect(fields.result.textContent).not.toContain(key)
 fields.logout.onclick()
 await fields.members.onclick()
 expect(fields.result.textContent).toContain('请先')
})

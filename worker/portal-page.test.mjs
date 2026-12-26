import {test, expect} from 'bun:test'
import {runInNewContext} from 'node:vm'
import {page} from './portal-page.mjs'

test('browser pairing requires explicit approval and posts the selected device and public challenge',async()=>{
  const html=page('test')
  const fields=Object.fromEntries(Array.from(html.matchAll(/ id="(\w+)"/g),m=>[m[1],{value:''}]))
  const requests=[]
  const device='1'.repeat(32),challenge='abcdef01'.repeat(8)
  let allow=false, cleaned=false
  const fetch=async(path,init)=>{
    requests.push({path,headers:init.headers,body:JSON.parse(init.body)})
    return {ok:true,json:async()=>({enabled:false})}
  }
  runInNewContext(html.match(/<script nonce="test">([\s\S]*)<\/script>/)[1],{
    document:{getElementById:id=>fields[id]},location:{hash:'#pair='+device+'.'+challenge},
    history:{replaceState:()=>{cleaned=true}},fetch,confirm:()=>allow
  })
  await new Promise(resolve=>setTimeout(resolve,0))
  expect(cleaned).toBe(true)
  expect(fields.pairCheck.textContent).toBe('ABCD-EF01')
  expect(fields.pairDevice.textContent).toBe(device)
  await fields.approve.onclick()
  fields.tenant.value='tenant'
  fields.owner.value='private'
  fields.device.value='changed'
  await fields.approve.onclick()
  expect(requests.map(r=>r.path)).toEqual(['/manage/status'])
  allow=true
  await fields.approve.onclick()
  expect(requests[1].path).toBe('/manage/approve')
  expect(requests[1].headers.Authorization).toBe('Bearer private')
  expect(requests[1].body).toEqual({tenant:'tenant',device,challenge})
  expect(fields.approve.disabled).toBe(true)
})

test('pairing accepts a password session and stops when it is cleared',async()=>{
  const html=page('test')
  const fields=Object.fromEntries(Array.from(html.matchAll(/ id="(\w+)"/g),m=>[m[1],{value:''}]))
  const device='8'.repeat(32),challenge='f'.repeat(64)
  const approvals=[]
  const fetch=async(path,init)=>{
    if(path==='/manage/password-info')return Response.json({salt:'a'.repeat(32)})
    if(path==='/manage/approve')approvals.push(init.headers.Authorization)
    return Response.json({enabled:false})
  }
  runInNewContext(html.match(/<script nonce="test">([\s\S]*)<\/script>/)[1],{
    document:{getElementById:id=>fields[id]},location:{hash:'#pair='+device+'.'+challenge},
    history:{replaceState:()=>{}},fetch,confirm:()=>true,crypto,TextEncoder,btoa
  })
  fields.tenant.value='web-'+'b'.repeat(32)
  fields.password.value='local test passphrase'
  await fields.login.onclick()
  expect(fields.owner.value).toBe('')
  await fields.approve.onclick()
  expect(approvals[0]).toMatch(/^Bearer [a-zA-Z0-9_-]{43}$/)
  fields.logout.onclick()
  await fields.approve.onclick()
  expect(approvals.length).toBe(1)
})

test('management page sends credentials only in the intended headers', async () => {
  const html = page('test')
  const fields = Object.fromEntries(Array.from(html.matchAll(/ id="(\w+)"/g), m=>[m[1],{value:''}]))
  const requests = []
  const fetch = async (path, init) => {
    requests.push([path,init.headers.Authorization,init.body])
    const data = {
      status:{enabled:false},policy:{enabled:true},signup:{tenant:'tenant',owner:'private'},
      issue:{code:'single',tenant:'tenant',device:'alice',expires:10000},revoke:{revoked:'alice'}
    }[path.split('/').pop()]
    return {ok:true,json:async()=>data}
  }
  runInNewContext(html.match(/<script nonce="test">([\s\S]*)<\/script>/)[1], {
    document:{getElementById:id=>fields[id]},location:{origin:'https://example.org'},fetch,confirm:()=>true
  })
  await new Promise(resolve=>setTimeout(resolve,0))
  expect(fields.signup.disabled).toBe(true)
  fields.operator.value='secret'
  await fields.open.onclick()
  expect(fields.signup.disabled).toBe(false)
  await fields.signup.onclick()
  expect(fields.owner.value).toBe('private')
  fields.device.value='alice'
  await fields.issue.onclick()
  expect(fields.result.textContent).toContain('agent-mail device pair --url https://example.org --tenant tenant')
  expect(fields.result.textContent).toContain('single')
  await fields.revoke.onclick()
  expect(requests.map(r=>r[1])).toEqual([undefined,'Bearer secret',undefined,'Bearer private','Bearer private'])
  for (const [path,,body] of requests) expect(path+body).not.toMatch(/private|secret|single/)
})

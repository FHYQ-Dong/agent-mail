import {DurableObject} from 'cloudflare:workers'
import {TenantQueue} from './queue.mjs'
import {route} from './relay.mjs'
import {page} from './portal-page.mjs'

export {TenantQueue as MailQueue}
const hex = /^[a-f0-9]{64}$/
const id = /^[a-f0-9]{32}$/
const token = () => btoa(String.fromCharCode(...crypto.getRandomValues(new Uint8Array(32))))
  .replaceAll('+','-').replaceAll('/','_').replaceAll('=','')
const hash = async text => Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',
  new TextEncoder().encode(text))), b=>b.toString(16).padStart(2,'0')).join('')
const reply = (status,data) => Response.json(data,{status,headers:{'Cache-Control':'no-store'}})
const deny = {status:403,data:{error:'denied'}}
// SQLite NOCASE folds ASCII only. The other allowed letters are uncased Han.
const validName = /^[a-zA-Z0-9\p{Script=Han}][a-zA-Z0-9\p{Script=Han}._-]{2,31}$/u
const invalidProfile = {status:400,data:{error:'invalid profile'}}
const nameTaken = {status:409,data:{error:'username taken'}}
const sessionSeconds=7*24*60*60
const signedOut={status:401,data:{error:'sign in required'}}

async function browserContext(req,url,action,body){
  const local=url.protocol==='http:'&&['localhost','127.0.0.1','[::1]'].includes(url.hostname)
  const name=local?'agent_mail_local':'__Host-agent_mail'
  const attrs='; Path=/; HttpOnly; SameSite=Strict'+(local?'':'; Secure')
  const cookie=(req.headers.get('Cookie')||'').split(';').map(x=>x.trim()).find(x=>x.startsWith(name+'='))
  const raw=cookie?.slice(name.length+1)
  const start=action==='login'||(action==='signup'&&body.signIn===true)
  const required=start||action==='session'||action==='logout'
  const sameOrigin=(local||url.protocol==='https:')&&req.headers.get('Origin')===url.origin
  if(required&&!sameOrigin)return null
  const next=start?token():null
  const current=sameOrigin&&raw&&/^[a-zA-Z0-9_-]{43}$/.test(raw)?await hash(raw):null
  return {
    // A browser session must never rescue a bad explicit Authorization header.
    auth:{current,useCookie:!!current&&!req.headers.has('Authorization'),next:next?await hash(next):null},
    setCookie:next?name+'='+next+attrs+'; Max-Age='+sessionSeconds:
      action==='logout'?name+'='+attrs+'; Max-Age=0':null
  }
}

function profileFields(body){
  const {username,displayName=''}=body
  if(typeof username!=='string'||typeof displayName!=='string')return null
  const name=username.trim().normalize('NFC')
  const label=displayName.trim().normalize('NFC')
  if(!validName.test(name)||[...label].length>64||/[\p{Cc}\p{Cs}\p{Bidi_Control}]/u.test(label))return null
  return {username:name,displayName:label}
}

// Names are optional display metadata. Never use them for routing or identity.
function saveDeviceName(sql,tenant,device,input){
  const invalid={status:400,data:{error:'invalid device name'}}
  if(typeof input!=='string'||/[\p{Cc}\p{Cs}\p{Zl}\p{Zp}\p{Bidi_Control}]/u.test(input))return invalid
  const name=input.trim()
  if([...name].length>64)return invalid
  if(name)sql('INSERT OR REPLACE INTO device_names VALUES(?,?,?)',tenant,device,name)
  else sql('DELETE FROM device_names WHERE tenant=? AND device=?',tenant,device)
  return {status:200,data:{tenant,device,name}}
}

// One serialized authority for a small private deployment. Message queues live separately.
export class MailAccounts extends DurableObject {
  constructor(ctx,env){
    super(ctx,env)
    this.sql=(q,...args)=>ctx.storage.sql.exec(q,...args).toArray()
    this.sql('CREATE TABLE IF NOT EXISTS tenants (tenant TEXT COLLATE NOCASE PRIMARY KEY, owner TEXT NOT NULL, displayName TEXT NOT NULL)')
    this.sql('CREATE TABLE IF NOT EXISTS browser_sessions (digest TEXT PRIMARY KEY, tenant TEXT NOT NULL, expires INTEGER NOT NULL)')
    this.sql('CREATE INDEX IF NOT EXISTS browser_sessions_tenant ON browser_sessions(tenant,expires)')
    this.sql('CREATE TABLE IF NOT EXISTS tenant_passwords (tenant TEXT PRIMARY KEY, salt TEXT NOT NULL, failed INTEGER DEFAULT 0, until_ms INTEGER DEFAULT 0)')
    this.sql('CREATE TABLE IF NOT EXISTS codes (tenant TEXT, device TEXT, digest TEXT UNIQUE, expires INTEGER, PRIMARY KEY(tenant,device))')
    this.sql('CREATE TABLE IF NOT EXISTS devices (tenant TEXT, device TEXT, digest TEXT UNIQUE, PRIMARY KEY(tenant,device))')
    this.sql('CREATE TABLE IF NOT EXISTS device_names (tenant TEXT, device TEXT, name TEXT NOT NULL, PRIMARY KEY(tenant,device))')
    this.sql('CREATE TABLE IF NOT EXISTS cards (tenant TEXT, device TEXT, card TEXT, PRIMARY KEY(tenant,device))')
    this.sql('CREATE TABLE IF NOT EXISTS peer_requests (tenant TEXT, sender TEXT, target TEXT, expires INTEGER NOT NULL, PRIMARY KEY(tenant,sender,target))')
    this.sql('CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, enabled INTEGER)')
  }
  authenticate(digest){
    const [row]=this.sql('SELECT tenant,device FROM devices WHERE digest=?',digest)
    if(!row)return null
    return {...row,devices:this.sql('SELECT device FROM devices WHERE tenant=?',row.tenant).map(x=>x.device)}
  }
  deviceProfile(digest,update){
    const [row]=this.sql("SELECT tenant,device,COALESCE(name,'') AS name FROM devices LEFT JOIN device_names USING(tenant,device) WHERE digest=?",digest)
    if(!row)return {status:401,data:{error:'unauthorized'}}
    // No await between checking the credential and writing its own label.
    if(update)return saveDeviceName(this.sql,row.tenant,row.device,update.name)
    return {status:200,data:row}
  }
  // A request is only a short-lived UI hint. Both endpoints verify keys and grant access locally.
  peers(digest,target){
    const sql=this.sql
    const [who]=sql('SELECT tenant,device FROM devices WHERE digest=?',digest)
    if(!who)return {status:401,data:{error:'unauthorized'}}
    const {tenant,device}=who
    const now=Date.now()
    if(target){
      if(!id.test(target)||target===device||
         !sql('SELECT 1 FROM devices WHERE tenant=? AND device=?',tenant,target).length||
         !sql('SELECT 1 FROM cards WHERE tenant=? AND device=?',tenant,device).length)return deny
      // At most one row per ordered pair of enrolled devices. Retries do not extend a live request.
      sql('DELETE FROM peer_requests WHERE tenant=? AND expires<=?',tenant,now)
      sql('INSERT OR IGNORE INTO peer_requests VALUES(?,?,?,?)',tenant,device,target,now+300000)
      return {status:200,data:{tenant,device,target}}
    }
    const devices=sql(`SELECT d.device,COALESCE(n.name,'') AS name,c.device IS NOT NULL AS published,
      EXISTS(SELECT 1 FROM peer_requests WHERE tenant=d.tenant AND sender=d.device AND target=? AND expires>?) AS incoming,
      EXISTS(SELECT 1 FROM peer_requests WHERE tenant=d.tenant AND sender=? AND target=d.device AND expires>?) AS outgoing
      FROM devices d LEFT JOIN device_names n USING(tenant,device) LEFT JOIN cards c USING(tenant,device)
      WHERE d.tenant=? AND d.device<>? ORDER BY d.device`,device,now,device,now,tenant,device)
      .map(d=>({device:d.device,name:d.name,published:!!d.published,incoming:!!d.incoming,outgoing:!!d.outgoing}))
    return {status:200,data:{tenant,device,devices}}
  }
  card(tenant,digest,device,card){
    const who=this.authenticate(digest)
    if(!who || who.tenant!==tenant || !who.devices.includes(device))return deny
    if(card){
      if(who.device!==device)return deny
      this.sql('INSERT OR REPLACE INTO cards VALUES(?,?,?)',tenant,device,JSON.stringify(card))
    }
    const [row]=this.sql('SELECT card FROM cards WHERE tenant=? AND device=?',tenant,device)
    return row?{status:200,data:JSON.parse(row.card)}:{status:404,data:{error:'card unavailable'}}
  }
  async manage(action,body,credential,browser={}){
    const secret = this.env.AGENT_MAIL_OPERATOR
    const operator = typeof secret==='string' && secret.length>=32 && credential===await hash(secret)
    const fresh = token()
    const digest = await hash(fresh)
    return this.ctx.storage.transactionSync(()=>{
      const sql=this.sql
      const {device}=body
      let {tenant}=body
      const byName=name=>sql('SELECT tenant FROM tenants WHERE tenant=?',name)[0]?.tenant
      const now=Date.now()
      const profileFor=key=>{
        const [row]=sql('SELECT displayName FROM tenants WHERE tenant=?',key)
        return {tenant:key,username:key,displayName:row.displayName}
      }
      const startSession=key=>{
        if(browser.current)sql('DELETE FROM browser_sessions WHERE digest=?',browser.current)
        sql('DELETE FROM browser_sessions WHERE expires<=?',now)
        sql('DELETE FROM browser_sessions WHERE digest IN (SELECT digest FROM browser_sessions WHERE tenant=? ORDER BY expires DESC LIMIT -1 OFFSET 15)',key)
        sql('INSERT INTO browser_sessions VALUES(?,?,?)',browser.next,key,now+sessionSeconds*1000)
      }
      const ok=data=>({status:200,data})
      const created=data=>({status:201,data})
      const conflict={status:409,data:{error:'device exists or capacity reached'}}
      const enabled=sql("SELECT enabled FROM settings WHERE key='signup'")[0]?.enabled===1
      if(action==='policy'){
        if(!operator||typeof body.enabled!=='boolean')return deny
        sql("INSERT OR REPLACE INTO settings VALUES('signup',?)",Number(body.enabled))
        return ok({enabled:body.enabled})
      }
      if(action==='status')return ok({enabled})
      if(action==='logout'){
        if(browser.current)sql('DELETE FROM browser_sessions WHERE digest=?',browser.current)
        return ok({signedOut:true})
      }
      const active=browser.useCookie?sql('SELECT tenant FROM browser_sessions WHERE digest=? AND expires>?',browser.current,now)[0]?.tenant:null
      if(action==='session')return active?ok(profileFor(active)):signedOut
      if(action==='signup'){
        if(!enabled&&!operator)return deny
        if(sql('SELECT count(*) n FROM tenants')[0].n>=128)return conflict
        const profile=profileFields(body)
        if(!profile)return invalidProfile
        const name=profile.username
        if(byName(name))return nameTaken
        const password='salt' in body || 'verifier' in body
        if(password){
          if(typeof body.salt!=='string'||!id.test(body.salt)||typeof body.verifier!=='string'||!hex.test(body.verifier))return deny
          sql('INSERT INTO tenants VALUES(?,?,?)',name,body.verifier,profile.displayName)
          sql('INSERT INTO tenant_passwords (tenant,salt) VALUES(?,?)',name,body.salt)
        }else{
          sql('INSERT INTO tenants VALUES(?,?,?)',name,digest,profile.displayName)
        }
        if(browser.next)startSession(name)
        return created({tenant:name,...profile,...(password?{}:{owner:fresh})})
      }
      // The CLI keeps a random verifier. Only its SHA-256 challenge is shown
      // to the browser. Do not store requests from unauthenticated pollers.
      if(action==='poll'){
        if(!credential||typeof device!=='string'||!id.test(device))return deny
        const [grant]=sql('SELECT tenant,expires FROM codes WHERE digest=? AND device=? AND expires>?',
          'browser:'+credential,device,Date.now())
        if(!grant)return {status:202,data:{pending:true}}
        sql('UPDATE codes SET digest=? WHERE tenant=? AND device=?',digest,grant.tenant,device)
        return ok({tenant:grant.tenant,device,code:fresh,expires:grant.expires})
      }
      // Use the registered spelling for all device routes and message contexts.
      if(typeof tenant!=='string')return deny
      const name=tenant.trim().normalize('NFC')
      if(!validName.test(name))return deny
      tenant=byName(name)
      if(!tenant)return deny
      if(action==='password-info'){
        const [row]=sql('SELECT salt FROM tenant_passwords WHERE tenant=?',tenant)
        return row?ok(row):deny
      }
      const ownerAction=['members','profile','issue','approve','revoke','rename-device'].includes(action)
      const viaCookie=ownerAction&&!credential&&browser.useCookie
      if(viaCookie&&(!active||active!==tenant))return signedOut
      if(!credential&&!viaCookie)return deny
      sql('DELETE FROM codes WHERE expires<=?',now)
      if((ownerAction||action==='login')&&!viaCookie){
        const [pw]=sql('SELECT failed,until_ms FROM tenant_passwords WHERE tenant=?',tenant)
        if(pw && pw.until_ms>now && pw.failed>=8)return {status:429,data:{error:'retry later'}}
        if(!sql('SELECT 1 FROM tenants WHERE tenant=? AND owner=?',tenant,credential).length){
          if(pw)sql('UPDATE tenant_passwords SET failed=?,until_ms=? WHERE tenant=?',
            pw.until_ms>now?pw.failed+1:1,pw.until_ms>now?pw.until_ms:now+60000,tenant)
          return deny
        }
        if(pw?.failed)sql('UPDATE tenant_passwords SET failed=0,until_ms=0 WHERE tenant=?',tenant)
        if(action==='login'){
          startSession(tenant)
          return ok(profileFor(tenant))
        }
      }
      if(ownerAction){
        if(action==='members'){
          const members={devices:sql("SELECT device,COALESCE(name,'') AS name FROM devices LEFT JOIN device_names USING(tenant,device) WHERE tenant=?",tenant),
            pending:sql('SELECT device,expires FROM codes WHERE tenant=?',tenant)}
          if(body.profile!==true)return ok(members)
          return ok({...members,...profileFor(tenant)})
        }
        if(action==='profile'){
          const profile=profileFields({username:tenant,...body})
          if(!profile||profile.username!==tenant)return invalidProfile
          sql('UPDATE tenants SET displayName=? WHERE tenant=?',profile.displayName,tenant)
          return ok({tenant,...profile})
        }
      }
      if(typeof device!=='string'||!id.test(device))return deny
      if(action==='rename-device'){
        if(!sql('SELECT 1 FROM devices WHERE tenant=? AND device=?',tenant,device).length)return deny
        return saveDeviceName(sql,tenant,device,body.name)
      }
      if(action==='revoke'){
        sql('DELETE FROM peer_requests WHERE tenant=? AND (sender=? OR target=?)',tenant,device,device)
        sql('DELETE FROM device_names WHERE tenant=? AND device=?',tenant,device)
        sql('DELETE FROM cards WHERE tenant=? AND device=?',tenant,device)
        sql('DELETE FROM codes WHERE tenant=? AND device=?',tenant,device)
        sql('DELETE FROM devices WHERE tenant=? AND device=?',tenant,device)
        return ok({tenant,revoked:device})
      }
      if(action==='issue'||action==='approve'){
        if(sql('SELECT 1 FROM devices WHERE tenant=? AND device=?',tenant,device).length ||
           sql('SELECT count(*) n FROM codes WHERE tenant=?',tenant)[0].n>=16)return conflict
        const expires=now+300000
        if(action==='approve'){
          if(typeof body.challenge!=='string'||!hex.test(body.challenge))return deny
          const pending='browser:'+body.challenge
          if(sql('SELECT 1 FROM codes WHERE digest=?',pending).length)return conflict
          sql('INSERT OR REPLACE INTO codes VALUES(?,?,?,?)',tenant,device,pending,expires)
          return created({tenant,device,expires})
        }
        sql('INSERT OR REPLACE INTO codes VALUES(?,?,?,?)',tenant,device,digest,expires)
        return created({tenant,device,code:fresh,expires})
      }
      if(action==='redeem'){
        // The client's encryption context includes the exact tenant spelling.
        // Reject typos before consuming a code or reserving the device.
        if(body.tenant!==tenant)return deny
        if(typeof body.digest!=='string'||!hex.test(body.digest)||
          !sql('SELECT 1 FROM codes WHERE tenant=? AND device=? AND digest=? AND expires>?',tenant,device,credential,now).length)return deny
        if(sql('SELECT count(*) n FROM devices WHERE tenant=?',tenant)[0].n>=32)return conflict
        sql('INSERT INTO devices VALUES(?,?,?)',tenant,device,body.digest)
        sql('DELETE FROM codes WHERE tenant=? AND device=?',tenant,device)
        return created({tenant,device})
      }
      return deny
    })
  }
}

export default {
  async fetch(req,env){
    try{
      const url=new URL(req.url)
      if(url.search)return reply(400,{error:'no query parameters'})
      if(req.method==='GET'&&url.pathname==='/'){
        const nonce=token()
        return new Response(page(nonce),{headers:{
          'Content-Type':'text/html; charset=utf-8','Cache-Control':'no-store','Referrer-Policy':'no-referrer',
          'X-Content-Type-Options':'nosniff','Content-Security-Policy':
            "default-src 'none'; form-action 'none'; frame-ancestors 'none'; base-uri 'none'; connect-src 'self'; style-src 'nonce-"+nonce+"'; script-src 'nonce-"+nonce+"'"
        }})
      }
      const accounts=env.ACCOUNTS.getByName('accounts')
      const bearer=/^Bearer ([a-zA-Z0-9_-]{32,160})$/.exec(req.headers.get('Authorization')||'')?.[1]
      if(url.pathname.startsWith('/manage/')){
        if(req.method!=='POST'||req.headers.get('Content-Type')?.split(';')[0]!=='application/json'||
          (req.headers.has('Origin')&&req.headers.get('Origin')!==url.origin))return reply(403,deny.data)
        if(!req.headers.has('Content-Length')||Number(req.headers.get('Content-Length'))>2048)return reply(413,{error:'body size'})
        const action=url.pathname.slice(8)
        const body=await req.json().catch(()=>null)
        if(!body||Array.isArray(body)||typeof body!=='object')return reply(400,{error:'invalid body'})
        const browser=await browserContext(req,url,action,body)
        if(!browser)return reply(403,deny.data)
        const result=await accounts.manage(action,body,bearer?await hash(bearer):null,browser.auth)
        if(action==='revoke'&&result.status===200)
          await env.MAILBOXES.getByName(result.data.tenant).receive(result.data.tenant,{action:'revoke',target:body.device})
        const response=reply(result.status,result.data)
        if(response.ok&&browser.setCookie)response.headers.set('Set-Cookie',browser.setCookie)
        return response
      }
      if(!bearer||!/^amw_[\w-]{43}$/.test(bearer))return reply(401,{error:'unauthorized'})
      const digest=await hash(bearer)
      const requestTarget=/^\/v1\/devices\/([a-f0-9]{32})\/request$/.exec(url.pathname)?.[1]
      if(url.pathname==='/v1/devices'||requestTarget){
        if(req.method!==(requestTarget?'PUT':'GET'))return reply(405,deny.data)
        if(req.body&&req.headers.get('Content-Length')!=='0')return reply(400,{error:'expected empty body'})
        const result=await accounts.peers(digest,requestTarget)
        return reply(result.status,result.data)
      }
      if(url.pathname==='/v1/me'){
        let update=null
        if(req.method==='PUT'){
          if(req.headers.get('Content-Type')?.split(';')[0]!=='application/json')return reply(400,{error:'expected JSON'})
          if(!req.headers.has('Content-Length')||Number(req.headers.get('Content-Length'))>2048)return reply(413,{error:'body size'})
          update=await req.json().catch(()=>null)
          if(!update||typeof update!=='object'||Object.keys(update).join()!=='name')return reply(400,{error:'expected device name'})
        }else if(req.method!=='GET')return reply(405,deny.data)
        const result=await accounts.deviceProfile(digest,update)
        return reply(result.status,result.data)
      }
      const who=await accounts.authenticate(digest)
      if(!who)return reply(401,{error:'unauthorized'})
      const {tenant}=who
      const target=/^\/v1\/cards\/([a-f0-9]{32})$/.exec(url.pathname)?.[1]
      if(target){
        let card=null
        if(req.method==='PUT'){
          if(target!==who.device||!req.headers.has('Content-Length')||Number(req.headers.get('Content-Length'))>1024)return reply(403,deny.data)
          card=await req.json().catch(()=>null)
          if(!card||Object.keys(card).sort().join(',')!=='box,encryption,signing,tenant'||
             card.tenant!==tenant||card.box!=='00000000-0000-0000-0000-000000000000'||
             ![card.signing,card.encryption].every(k=>typeof k==='string'&&/^[A-Za-z0-9+/]{43}=$/.test(k)))return reply(400,{error:'invalid card'})
        }else if(req.method!=='GET')return reply(405,deny.data)
        const result=await accounts.card(tenant,digest,target,card)
        return reply(result.status,result.data)
      }
      const registry={keys:new Map([[bearer,{tenant,device:who.device}]]),tenants:new Map([[tenant,new Set(who.devices)]])}
      const mailbox=env.MAILBOXES.getByName(tenant)
      return await route(req,registry,(_,cmd)=>mailbox.receive(tenant,cmd),
        (_,device)=>mailbox.fetch('https://mail.internal/'+device,{headers:{Upgrade:'websocket'}}))
    }catch{return reply(503,{error:'service unavailable'})}
  }
}

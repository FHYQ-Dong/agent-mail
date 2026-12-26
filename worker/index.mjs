import {DurableObject} from 'cloudflare:workers'
import {TenantQueue} from './queue.mjs'
import {route} from './relay.mjs'
import {page} from './portal-page.mjs'

export {TenantQueue}
const hex = /^[a-f0-9]{64}$/
const id = /^[a-f0-9]{32}$/
const tenantId = /^web-[a-f0-9]{32}$/
const token = () => btoa(String.fromCharCode(...crypto.getRandomValues(new Uint8Array(32))))
  .replaceAll('+','-').replaceAll('/','_').replaceAll('=','')
const hash = async text => Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',
  new TextEncoder().encode(text))), b=>b.toString(16).padStart(2,'0')).join('')
const reply = (status,data) => Response.json(data,{status,headers:{'Cache-Control':'no-store'}})
const deny = {status:403,data:{error:'denied'}}

// One serialized authority for a small private deployment. Message queues live separately.
export class Accounts extends DurableObject {
  constructor(ctx,env){
    super(ctx,env)
    this.sql=(q,...args)=>ctx.storage.sql.exec(q,...args).toArray()
    this.sql('CREATE TABLE IF NOT EXISTS tenants (tenant TEXT PRIMARY KEY, owner TEXT NOT NULL)')
    this.sql('CREATE TABLE IF NOT EXISTS tenant_passwords (tenant TEXT PRIMARY KEY, salt TEXT NOT NULL, failed INTEGER DEFAULT 0, until_ms INTEGER DEFAULT 0)')
    this.sql('CREATE TABLE IF NOT EXISTS codes (tenant TEXT, device TEXT, digest TEXT UNIQUE, expires INTEGER, PRIMARY KEY(tenant,device))')
    this.sql('CREATE TABLE IF NOT EXISTS devices (tenant TEXT, device TEXT, digest TEXT UNIQUE, PRIMARY KEY(tenant,device))')
    this.sql('CREATE TABLE IF NOT EXISTS cards (tenant TEXT, device TEXT, card TEXT, PRIMARY KEY(tenant,device))')
    this.sql('CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, enabled INTEGER)')
  }
  authenticate(tenant,digest){
    const [row]=this.sql('SELECT device FROM devices WHERE tenant=? AND digest=?',tenant,digest)
    if(!row)return null
    return {device:row.device, devices:this.sql('SELECT device FROM devices WHERE tenant=?',tenant).map(x=>x.device)}
  }
  card(tenant,digest,device,card){
    const who=this.authenticate(tenant,digest)
    if(!who || !who.devices.includes(device))return deny
    if(card){
      if(who.device!==device)return deny
      this.sql('INSERT OR REPLACE INTO cards VALUES(?,?,?)',tenant,device,JSON.stringify(card))
    }
    const [row]=this.sql('SELECT card FROM cards WHERE tenant=? AND device=?',tenant,device)
    return row?{status:200,data:JSON.parse(row.card)}:{status:404,data:{error:'card unavailable'}}
  }
  async manage(action,body,credential){
    const secret = this.env.AGENT_MAIL_OPERATOR
    const operator = typeof secret==='string' && secret.length>=32 && credential===await hash(secret)
    const fresh = token()
    const digest = await hash(fresh)
    return this.ctx.storage.transactionSync(()=>{
      const sql=this.sql
      const {tenant,device}=body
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
      if(action==='signup'){
        if(!enabled&&!operator)return deny
        if(sql('SELECT count(*) n FROM tenants')[0].n>=128)return conflict
        const name='web-'+crypto.randomUUID().replaceAll('-','')
        if('salt' in body || 'verifier' in body){
          if(typeof body.salt!=='string'||!id.test(body.salt)||typeof body.verifier!=='string'||!hex.test(body.verifier))return deny
          sql('INSERT INTO tenants VALUES(?,?)',name,body.verifier)
          sql('INSERT INTO tenant_passwords (tenant,salt) VALUES(?,?)',name,body.salt)
          return created({tenant:name})
        }
        sql('INSERT INTO tenants VALUES(?,?)',name,digest)
        return created({tenant:name,owner:fresh})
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
      if(typeof tenant!=='string'||!tenantId.test(tenant))return deny
      if(action==='password-info'){
        const [row]=sql('SELECT salt FROM tenant_passwords WHERE tenant=?',tenant)
        return row?ok(row):deny
      }
      if(!credential)return deny
      const now=Date.now()
      sql('DELETE FROM codes WHERE expires<=?',now)
      if(action==='members'||action==='issue'||action==='approve'||action==='revoke'){
        const [pw]=sql('SELECT failed,until_ms FROM tenant_passwords WHERE tenant=?',tenant)
        if(pw && pw.until_ms>now && pw.failed>=8)return {status:429,data:{error:'retry later'}}
        if(!sql('SELECT 1 FROM tenants WHERE tenant=? AND owner=?',tenant,credential).length){
          if(pw)sql('UPDATE tenant_passwords SET failed=?,until_ms=? WHERE tenant=?',
            pw.until_ms>now?pw.failed+1:1,pw.until_ms>now?pw.until_ms:now+60000,tenant)
          return deny
        }
        if(pw?.failed)sql('UPDATE tenant_passwords SET failed=0,until_ms=0 WHERE tenant=?',tenant)
        if(action==='members')return ok({devices:sql('SELECT device FROM devices WHERE tenant=?',tenant),
          pending:sql('SELECT device,expires FROM codes WHERE tenant=?',tenant)})
      }
      if(typeof device!=='string'||!id.test(device))return deny
      if(action==='revoke'){
        sql('DELETE FROM cards WHERE tenant=? AND device=?',tenant,device)
        sql('DELETE FROM codes WHERE tenant=? AND device=?',tenant,device)
        sql('DELETE FROM devices WHERE tenant=? AND device=?',tenant,device)
        return ok({revoked:device})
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
      const accounts=env.ACCOUNTS.getByName('accounts-v1')
      const bearer=/^Bearer ([a-zA-Z0-9_-]{32,160})$/.exec(req.headers.get('Authorization')||'')?.[1]
      if(url.pathname.startsWith('/manage/')){
        if(req.method!=='POST'||req.headers.get('Content-Type')?.split(';')[0]!=='application/json'||
          (req.headers.has('Origin')&&req.headers.get('Origin')!==url.origin))return reply(403,deny.data)
        if(!req.headers.has('Content-Length')||Number(req.headers.get('Content-Length'))>2048)return reply(413,{error:'body size'})
        const action=url.pathname.slice(8)
        const body=await req.json().catch(()=>null)
        if(!body||Array.isArray(body)||typeof body!=='object')return reply(400,{error:'invalid body'})
        const result=await accounts.manage(action,body,bearer?await hash(bearer):null)
        if(action==='revoke'&&result.status===200)
          await env.MAILBOXES.getByName(body.tenant).receive(body.tenant,{action:'revoke',target:body.device})
        return reply(result.status,result.data)
      }
      const tenant=bearer&&/^amw_(web-[a-f0-9]{32})_[\w-]{43}$/.exec(bearer)?.[1]
      const who=tenant&&await accounts.authenticate(tenant,await hash(bearer))
      if(!who)return reply(401,{error:'unauthorized'})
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
        const result=await accounts.card(tenant,await hash(bearer),target,card)
        return reply(result.status,result.data)
      }
      const registry={keys:new Map([[bearer,{tenant,device:who.device}]]),tenants:new Map([[tenant,new Set(who.devices)]])}
      const mailbox=env.MAILBOXES.getByName(tenant)
      return await route(req,registry,(_,cmd)=>mailbox.receive(tenant,cmd),
        (_,device)=>mailbox.fetch('https://mail.internal/'+device,{headers:{Upgrade:'websocket'}}))
    }catch{return reply(503,{error:'service unavailable'})}
  }
}

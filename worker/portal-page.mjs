import {passwordFields, passwordScript} from './password-page.mjs'
export function page(nonce){
return `<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Agent Mail · 设备管理</title>
<style nonce="${nonce}">
*{box-sizing:border-box}body{margin:auto;max-width:850px;padding:28px 18px;background:#f4f6f8;color:#142738;font:16px/1.6 system-ui}
header,nav{display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:10px}
h1{letter-spacing:-1px}h2{margin:0;font-size:19px}section,details{padding:22px;background:white;border:1px solid #dce3e8;border-radius:12px;margin:15px 0}
label{display:block;margin:12px 0}input,button{font:inherit;border:1px solid #afbdc9;padding:9px 12px;border-radius:7px}
input{display:block;width:100%;font-family:monospace}button{cursor:pointer;background:#176250;color:white;border:none}
button.warn{background:#963c30}button.light{color:#284353;background:#e6edf0}
p,summary{color:#486270}summary{cursor:pointer}code,output{overflow-wrap:anywhere}
output{display:block;white-space:pre-wrap;padding:16px;background:#142738;color:#c8f8ed;border-radius:8px}
</style>
<header><h1>Agent Mail</h1><strong id="state">正在检查注册状态</strong></header>
<section><nav><h2>租户身份</h2><button id="signup">注册新租户</button></nav>
<p>注册时自动分配租户 ID。已有租户请用 ID 和密码登录，或直接填写原有管理密钥。</p>
<label>租户 ID<input id="tenant" autocomplete="username"></label>
${passwordFields}
<label>租户管理密钥（仅密钥模式）<input id="owner" type="password" autocomplete="off"></label>
<button id="members" class="light">查询设备</button></section>
<section id="pairing" hidden><h2>确认连接这台设备</h2>
<p>仅批准自己刚刚发起的请求。请先核对终端上的设备 ID 和校验码，不要批准他人发来的链接。</p>
<p>设备 ID　<code id="pairDevice"></code><br>校验码　<strong id="pairCheck"></strong></p>
<button id="approve">校验码一致，批准设备</button><p id="pairStatus" aria-live="polite"></p></section>
<section><h2>设备授权</h2>
<p>在设备上执行 <code>agent-mail device init</code>，核对设备 ID 后签发单次授权码。5 分钟内在该设备输入，勿发给模型。</p>
<label>设备 ID<input id="device" maxlength="32" autocomplete="off"></label>
<nav><button id="issue">签发授权码</button><button id="revoke" class="warn">撤销此设备</button></nav></section>
<output id="result" aria-live="polite">等待操作</output>
<details><summary>站点管理员</summary>
<label>站点管理密钥<input type="password" id="operator" autocomplete="off"></label>
<nav><button id="open">允许自注册</button><button class="light" id="close">关闭自注册</button><button class="light" id="create">代建新租户</button></nav></details>
<script nonce="${nonce}">
const el=id=>document.getElementById(id)
const show=value=>el('result').textContent=value
${passwordScript}
async function run(action,key='',extra={}){
 const tenant=el('tenant').value.trim(),device=el('device').value.trim()
 const headers={'Content-Type':'application/json'}
 if(key)headers.Authorization='Bearer '+(key==='owner'?ownerKey(tenant):el(key).value.trim())
 const reg=action==='signup'?await registration():null
 if(reg)extra={salt:reg.salt,verifier:reg.verifier}
 const r=await fetch('/manage/'+action,{method:'POST',headers,body:JSON.stringify({tenant,device,...extra})})
 const data=await r.json()
 if(!r.ok)throw Error(r.status+' · '+data.error)
 if(action==='status'||action==='policy'){
   el('state').textContent=data.enabled?'自注册已开放':'自注册已关闭'
   el('signup').disabled=!data.enabled
   if(action==='policy')show(el('state').textContent)
 }else if(action==='signup'){
   el('tenant').value=data.tenant
   clearLogin()
   if(reg){
    session={tenant:data.tenant,key:reg.key}
    show('已使用密码注册并登录，请保存租户 ID：'+data.tenant)
    return
   }
   el('owner').value=data.owner
   show('请立即保存租户 ID 和密钥。\\n'+data.tenant+'\\n'+data.owner)
 }else if(action==='approve'){
   el('pairStatus').textContent='已批准。请返回终端查看登记结果。'
   el('approve').disabled=true
 }else if(action==='issue'){
   show('设备 '+data.device+'\\nagent-mail device pair --url '+location.origin+' --tenant '+data.tenant+'\\n一次性码 '+data.code+'\\n到期时间 '+new Date(data.expires).toLocaleString())
 }else show(JSON.stringify(data,null,2))
}
for(const [id,args] of Object.entries({signup:['signup'],members:['members','owner'],issue:['issue','owner'],revoke:['revoke','owner'],open:['policy','operator',{enabled:true}],close:['policy','operator',{enabled:false}],create:['signup','operator']})){
 el(id).onclick=async()=>{
  if(id==='revoke'&&!confirm('确认撤销设备 '+el('device').value+' 吗？'))return
  if((id==='signup'||id==='create')&&el('owner').value&&!confirm('请先保存原有租户密钥，继续创建新租户吗？'))return
  el(id).disabled=true
  try{await run(...args)}catch(e){show(e.message)}finally{el(id).disabled=false}
 }
}
const pairing=/^#pair=([0-9a-f]{32})[.]([0-9a-f]{64})$/.exec(location.hash||'')
if(pairing){
 const [,device,challenge]=pairing
 const check=challenge.slice(0,4).toUpperCase()+'-'+challenge.slice(4,8).toUpperCase()
 history.replaceState(null,'','/')
 el('pairing').hidden=false
 el('pairDevice').textContent=device
 el('pairCheck').textContent=check
 el('approve').onclick=async()=>{
  if(!el('tenant').value.trim()||(!el('owner').value.trim()&&session?.tenant!==el('tenant').value.trim())){
   el('pairStatus').textContent='请先完成租户身份验证。'
   return
  }
  if(!confirm('确认将终端上校验码为 '+check+' 的设备登记到租户 '+el('tenant').value.trim()+' 吗？'))return
  el('approve').disabled=true
  try{await run('approve','owner',{device,challenge})}
  catch(e){el('pairStatus').textContent=e.message;el('approve').disabled=false}
 }
}
run('status').catch(e=>show(e.message))
</script></html>`
}

import {passwordFields, passwordScript} from './password-page.mjs'

export function page(nonce){
return String.raw`<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Agent Mail · 账户与设备</title>
<style nonce="${nonce}">
*{box-sizing:border-box}
[hidden]{display:none!important}
body{margin:auto;max-width:580px;padding:clamp(20px,6vh,65px) 16px 50px;background:#f4f7f6;color:#162e30;font:15px/1.65 system-ui}
header,nav,h1,.check{display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap}
header{margin:0 2px 22px}
h1,h2,p{margin:0}
h1{font-size:24px;line-height:1.2;letter-spacing:-1px}
h2{font-size:19px}
svg{width:35px;height:35px}
section,#admin{padding:clamp(16px,4vw,26px);background:white;border:1px solid #dae4e0;border-radius:16px;margin:14px 0;box-shadow:0 3px 9px #12372f05}
label{display:block;margin:14px 0;font-weight:550}
input,button{font:inherit;border:1px solid #b4c8c2;padding:9px 13px;border-radius:8px;min-height:44px}
input{display:block;width:100%;margin-top:5px;font-weight:400;color:#172f2b;font-size:16px}
input::placeholder{color:#748580}
input:focus-visible,button:focus-visible,summary:focus-visible{outline:3px solid #71bda9;outline-offset:2px}
button{cursor:pointer;font-weight:600;background:#116450;color:white;border:none}
.wide{width:100%;margin:5px 0}
button:hover:not(:disabled){filter:brightness(.93)}
button:disabled{cursor:default;opacity:.6}
button.warn{color:#923629;background:#fff0ed}
button.light,.tabs{color:#264c46;background:#eaf1ef}
.tabs{border-radius:11px;padding:4px;margin-bottom:19px}
.tabs button{flex:1;background:transparent;color:#38544e;min-height:37px;padding:5px}
.tabs [aria-pressed="true"]{background:#fff;color:#125f51;box-shadow:0 1px 4px #0a382a22}
.check{justify-content:start;font-weight:400}
.check input{accent-color:#116450;width:17px;min-height:17px;margin:0}
p,summary,.muted{color:#45625d}
p{margin:8px 0}
.hint,.muted,#state{font-size:13px}
.hint{margin:8px 0 0}
#state{color:#45625d}
summary{cursor:pointer;font-weight:550}
details{margin-top:16px}
#admin{background:transparent;box-shadow:none;padding:15px 20px}
nav>div{min-width:0;flex:1}
code,output,#greeting,#handle{overflow-wrap:anywhere}
code{user-select:all}
output,#keyNotice{display:block;white-space:pre-wrap;padding:12px 16px;background:#e1f1eb;color:#174f42;border-radius:10px}
#keyNotice{margin-top:15px}
#keyNotice button{margin-top:8px}
output:empty{display:none}
output[data-error="true"]{background:#ffedea;color:#892b20}
#pairing{border-color:#5a9f8c}
#pairCheck{letter-spacing:2px}
#deviceList{list-style:none;margin:0;padding:0}
#deviceList li{display:flex;align-items:center;gap:12px;flex-wrap:wrap;padding:14px 0;border-bottom:1px solid #e3ebe8}
#deviceList li>div{flex:1;min-width:min(100%,185px);overflow-wrap:anywhere}
#deviceList code,#editingId{display:block;font-size:13px;color:#45625d;line-height:1.5}
#deviceList button{font-size:14px}
dialog{width:min(94vw,440px);border:0;border-radius:16px;color:inherit;padding:22px}
dialog::backdrop{background:#142e2d66}
#nameError{color:#923629}
#nameError:empty{display:none}
</style>
<header><h1><svg viewBox="0 0 36 36" aria-hidden="true"><rect width="36" height="36" rx="11" fill="#116450"/><path d="M7 12l11 8 11-8M8 24l6-5m14 5-6-5" fill="none" stroke="#fff" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/></svg>Agent Mail</h1><span id="state">检查注册状态…</span></header>
<main>
${passwordFields}
<output id="result" aria-live="polite">正在检查登录状态…</output>
<section id="pairing" hidden><h2>确认连接这台设备</h2>
<p>请核对终端上的设备 ID 和校验码。仅批准自己刚刚发起的请求。</p>
<p>设备 ID　<code id="pairDevice"></code><br>校验码　<strong id="pairCheck"></strong></p>
<button id="approve" disabled>校验码一致，批准设备</button><p id="pairStatus" aria-live="polite"></p></section>
<section id="manageDevices" hidden>
<nav><h2>设备管理</h2><button id="members" class="light">刷新设备</button></nav>
<p class="hint" id="deviceStatus" role="status"></p>
<ul id="deviceList" aria-label="我的设备"></ul>
<p class="hint">添加设备时，在该设备上运行 <code>agent-mail device pair</code>，然后在浏览器中确认。批准后请等终端显示登记成功，再刷新列表。</p>
<details><summary>手动签发授权码或撤销设备</summary>
<label>设备 ID<input id="device" maxlength="32" autocomplete="off"></label>
<p class="hint">单次授权码 5 分钟内有效，请在设备上输入。</p>
<nav><button id="issue">签发授权码</button><button id="revoke" class="warn">撤销此设备</button></nav></details></section>
<dialog id="deviceEditor" aria-labelledby="nameHeading">
<form id="nameForm">
<h2 id="nameHeading">设置设备名称</h2>
<code id="editingId"></code>
<label>设备名称<input id="deviceName" autocomplete="off" placeholder="例如 办公室电脑" aria-describedby="nameHint" autofocus></label>
<p id="nameHint" class="hint">最多 64 个字符，可重名。名称保存在中继，网页和该设备都能看到。改名不会改变设备 ID。</p>
<p id="nameError" role="alert"></p>
<nav><button id="clearName" type="button" class="light">清空</button>
<button id="cancelName" type="button" class="light">取消</button>
<button id="saveName" type="submit">保存</button></nav>
</form>
</dialog>
<details id="admin" hidden><summary>站点管理员</summary>
<label>站点管理密钥<input type="password" id="operator" autocomplete="off"></label>
<p class="hint">代建前请在注册页填写新账户资料，公开注册开关保持不变。</p>
<nav><button id="open">允许自注册</button><button class="light" id="close">关闭自注册</button><button class="light" id="create">代建新租户</button></nav></details>
</main>
<script nonce="${nonce}">
const el=id=>document.getElementById(id)
function show(value,error=false){
 el('result').textContent=value
 el('result').setAttribute('data-error',String(error))
}
let approved=false
${passwordScript}
async function post(action,body={},key=null){
 const version=memberVersion
 const headers={'Content-Type':'application/json'}
 if(key)headers.Authorization='Bearer '+key
 const r=await fetch('/manage/'+action,{method:'POST',credentials:'same-origin',headers,body:JSON.stringify(body)})
 const data=await r.json()
 if(action==='members'&&version!==memberVersion)return
 if(r.ok)return data
 if(action==='session'&&r.status===401)return null
 if(r.status===429)throw Error('尝试过多，请稍后再试')
 if(action==='login'||action==='password-info')throw Error('用户名或登录凭据有误')
 if(data.error==='username taken')throw Error('该用户名已被使用，请换一个')
 if(data.error==='invalid profile')throw Error('请检查用户名格式和显示名称长度')
 if(action==='rename-device'&&r.status===400)throw Error('请检查设备名称，最多 64 个字符，不能包含控制字符。')
 if(action==='rename-device'&&r.status===403)throw Error('无法修改此设备，请关闭窗口并刷新设备。')
 if(r.status===409)throw Error('设备已登记或已达到容量限制')
 if(r.status===401||r.status===403){
  if(session&&action!=='logout'){
   showSession(null)
   const message='登录已过期或账户已切换，请刷新页面后重新确认。'
   if(action==='members')show(message,true)
   throw Error(message)
  }
  throw Error('操作未获授权，请核对注册状态和凭据')
 }
 throw Error('请求失败，状态码 '+r.status)
}
function asOwner(action,body={}){
 if(!session)throw Error('请先登录')
 return post(action,{...body,tenant:session.tenant})
}
function operatorKey(){
 const value=el('operator').value.trim()
 if(!value)throw Error('请填写站点管理密钥')
 return value
}
let busy=false
function on(id,fn,form){
 const btn=el(id)
 const handler=async event=>{
  event?.preventDefault()
  if(busy||btn.disabled)return
  busy=true
  btn.disabled=true
  show('')
  try{await fn()}catch(e){show(e.message,true)}
  finally{
   busy=false
   btn.disabled=(id==='signup'&&!signupOpen)||(id==='approve'&&(approved||!session))
  }
 }
 btn.onclick=handler
 if(form)el(form).onsubmit=handler
}
function policy(data){
 signupOpen=data.enabled
 el('state').textContent=signupOpen?'自注册已开放':'自注册已关闭'
 setView(!el('registerForm').hidden)
}
on('signinTab',()=>{clearSecrets();setView(false)})
on('signupTab',()=>{clearSecrets();setView(true)})
el('keyOnly').onchange=()=>{
 el('newPasswords').hidden=el('keyOnly').checked
 el('newPassword').value=el('confirmPassword').value=''
}
on('login',()=>signIn(false),'loginForm')
on('keyLogin',()=>signIn(true))
on('signup',()=>register(false),'registerForm')
on('saveProfile',saveProfile,'profileForm')
on('hideKey',()=>{el('keyNotice').hidden=true;el('newKey').textContent=''})
on('logout',async()=>{
 await post('logout')
 showSession(null)
 show('已退出登录')
})
let memberVersion=0
function closeEditor(){
 el('deviceEditor').close()
 el('deviceName').value=el('editingId').textContent=el('nameError').textContent=''
}
function resetDevices(account){
 memberVersion++
 closeEditor()
 el('deviceList').replaceChildren()
 el('deviceStatus').textContent=''
 if(account)refreshDevices()
}
function editDevice(device,name){
 if(busy||!session)return
 el('editingId').textContent=device
 el('deviceName').value=name
 el('deviceEditor').showModal()
 el('deviceName').select()
}
function deviceRow({device,name},pending){
 const row=document.createElement('li')
 const info=document.createElement('div')
 const title=document.createElement('strong')
 const code=document.createElement('code')
 title.textContent=pending?'待登记':name||'未命名设备'
 code.textContent=device
 info.append(title,code)
 row.append(info)
 if(!pending){
  const edit=document.createElement('button')
  edit.className='light'
  edit.textContent=name?'改名':'命名'
  edit.setAttribute('aria-label',edit.textContent+' · '+(name||'未命名设备')+' · '+device.slice(-6))
  edit.onclick=()=>editDevice(device,name||'')
  row.append(edit)
 }
 return row
}
async function refreshDevices(){
 if(!session)throw Error('请先登录')
 const version=++memberVersion
 el('deviceStatus').textContent='正在查询设备…'
 try{
  const data=await asOwner('members')
  if(version!==memberVersion)return
  const {devices,pending}=data
  el('deviceList').replaceChildren(...devices.map(d=>deviceRow(d,false)),...pending.map(d=>deviceRow(d,true)))
  el('deviceStatus').textContent='已登记 '+devices.length+' 台 · 待登记 '+pending.length+' 台'
 }catch{
  if(version===memberVersion)el('deviceStatus').textContent='无法更新设备列表，请稍后刷新。'
 }
}
el('deviceEditor').oncancel=event=>{
 event.preventDefault()
 if(!busy)closeEditor()
}
el('cancelName').onclick=closeEditor
el('clearName').onclick=()=>{
 el('deviceName').value=''
 el('deviceName').focus()
}
el('nameForm').onsubmit=async event=>{
 event.preventDefault()
 if(busy||!session)return
 const device=el('editingId').textContent
 const value=el('deviceName').value
 const name=value.trim()
 if([...name].length>64||/[\p{Cc}\p{Cs}\p{Zl}\p{Zp}\p{Bidi_Control}]/u.test(value)){
  el('nameError').textContent='请使用最多 64 个字符，不能包含控制字符。'
  return
 }
 busy=true
 const controls=['saveName','cancelName','clearName','deviceName']
 for(const id of controls)el(id).disabled=true
 el('nameError').textContent=''
 try{
  await asOwner('rename-device',{device,name})
  closeEditor()
  show(name?'已保存设备名称':'已清除设备名称')
  await refreshDevices()
 }catch(e){
  if(session)el('nameError').textContent=e.message
  else show(e.message,true)
 }finally{
  busy=false
  for(const id of controls)el(id).disabled=false
 }
}
on('members',refreshDevices)
on('issue',async()=>{
 const device=el('device').value.trim()
 if(!/^[a-f0-9]{32}$/.test(device))throw Error('请填写有效的设备 ID')
 const data=await asOwner('issue',{device})
 show('设备 '+device+'\nagent-mail device pair --url '+location.origin+' --tenant '+data.tenant+'\n一次性码 '+data.code+'\n到期时间 '+new Date(data.expires).toLocaleString())
 await refreshDevices()
})
on('revoke',async()=>{
 const device=el('device').value.trim()
 if(!/^[a-f0-9]{32}$/.test(device))throw Error('请填写有效的设备 ID')
 if(!confirm('确认撤销设备 '+device+' 吗？'))return
 await asOwner('revoke',{device})
 show('已撤销设备 '+device)
 await refreshDevices()
})
on('create',()=>{
 if(el('registerForm').hidden){setView(true);show('请先填写注册资料，再点击代建新租户。');return}
 return register(true)
})
for(const id of ['open','close']){
 on(id,async()=>policy(await post('policy',{enabled:id==='open'},operatorKey())))
}
const pairing=/^#pair=([0-9a-f]{32})[.]([0-9a-f]{64})$/.exec(location.hash||'')
if(pairing){
 const [,device,challenge]=pairing
 const check=challenge.slice(0,4).toUpperCase()+'-'+challenge.slice(4,8).toUpperCase()
 history.replaceState(null,'','/')
 el('pairing').hidden=false
 el('pairDevice').textContent=device
 el('pairCheck').textContent=check
 on('approve',async()=>{
  if(!session||approved)return
  if(!confirm('确认将终端上校验码为 '+check+' 的设备登记到 '+(session.username||session.tenant)+' 吗？'))return
  await asOwner('approve',{device,challenge})
  approved=true
  el('pairStatus').textContent='已批准。请返回终端查看登记结果。'
 })
}
async function init(){
 try{
  const account=await post('session')
  showSession(account)
  show('')
 }catch(e){showSession(null);show('无法恢复登录，请检查网络后刷新。',true)}
}
init()
post('status').then(policy).catch(()=>{el('state').textContent='注册状态未知'})
</script></html>`
}

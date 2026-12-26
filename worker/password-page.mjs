// Browser-only code embedded in the nonce-protected management page.
export const passwordFields = `<label>租户密码<input type="password" id="password" autocomplete="current-password" placeholder="密码租户登录，或注册时设置"></label>
<label>确认新密码<input type="password" id="confirmPassword" autocomplete="new-password" placeholder="仅在设置注册密码时填写"></label>
<p>自设密码请用 15 至 128 个字符。注册时两项留空会签发随机管理密钥。两种方式都请保存租户 ID 和凭据，本站不提供找回。</p>
<button type="button" id="login">密码登录</button> <button type="button" id="logout" class="light">清空凭据</button>`

export const passwordScript = String.raw`
const encode64=bytes=>btoa(String.fromCharCode(...new Uint8Array(bytes))).replaceAll('+','-').replaceAll('/','_').replaceAll('=','')
const hexString=bytes=>Array.from(new Uint8Array(bytes),n=>n.toString(16).padStart(2,'0')).join('')
let session=null
function clearLogin(){
 session=null
 for(const id of ['owner','operator','password','confirmPassword'])el(id).value=''
 show('凭据已清空')
}
function ownerKey(tenant){
 if(el('owner').value.trim())return el('owner').value.trim()
 if(session && session.tenant===tenant)return session.key
 throw Error('请先用密码登录或填入租户管理密钥')
}
async function derive(password,salt){
 if(!globalThis.crypto?.subtle)throw Error('密码模式需要 HTTPS 和支持 Web Crypto 的浏览器')
 if(!/^[a-f0-9]{32}$/.test(salt))throw Error('无效的密码参数')
 const bytes=new TextEncoder()
 const seed=await crypto.subtle.importKey('raw',bytes.encode(password.normalize('NFC')),'PBKDF2',false,['deriveBits'])
 const bits=await crypto.subtle.deriveBits({name:'PBKDF2',hash:'SHA-256',iterations:600000,
  salt:bytes.encode('agent-mail/tenant/v1/'+salt)},seed,256)
 return encode64(bits)
}
async function registration(){
 const p=el('password').value.normalize('NFC')
 if(!p&&!el('confirmPassword').value)return null
 if([...p].length<15||[...p].length>128||!p.trim())throw Error('请设置 15 至 128 个字符的密码')
 if(p!==el('confirmPassword').value.normalize('NFC'))throw Error('两次密码不一致')
 const salt=hexString(crypto.getRandomValues(new Uint8Array(16)))
 const key=await derive(p,salt)
 const verifier=hexString(await crypto.subtle.digest('SHA-256',new TextEncoder().encode(key)))
 return {key,salt,verifier}
}
el('logout').onclick=clearLogin
el('login').onclick=async()=>{
 const tenant=el('tenant').value.trim(),password=el('password').value
 if(!tenant||!password){show('请填写租户 ID 和密码');return}
 const btn=el('login')
 btn.disabled=true
 clearLogin()
 try{
  const res=await fetch('/manage/password-info',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({tenant})})
  if(!res.ok)throw Error('请核对租户 ID 和登录方式')
  const {salt}=await res.json()
  const key=await derive(password,salt)
  if(tenant!==el('tenant').value.trim())throw Error('租户 ID 已变更，请重新登录')
  const r=await fetch('/manage/members',{method:'POST',headers:{'Content-Type':'application/json',Authorization:'Bearer '+key},body:JSON.stringify({tenant})})
  if(!r.ok)throw Error(r.status===429?'尝试过多，请稍后再试':'租户 ID 或密码有误')
  if(tenant!==el('tenant').value.trim())throw Error('租户 ID 已变更，请重新登录')
  session={tenant,key}
  show('已登录 · '+tenant)
 }catch(e){show(e.message)}finally{btn.disabled=false}
}
`

// Inline templates and script share the management page's CSP nonce.
export const passwordFields = `
<section id="auth" hidden>
 <nav class="tabs" aria-label="账户入口">
  <button id="signinTab" aria-pressed="true">登录</button>
  <button id="signupTab" aria-pressed="false">注册</button>
 </nav>
 <form id="loginForm">
  <label>用户名<input id="tenant" autocomplete="username" placeholder="输入用户名"></label>
  <label>密码<input id="password" type="password" autocomplete="current-password"></label>
  <button id="login" class="wide" type="submit">登录</button>
  <details id="keyOptions"><summary>使用租户管理密钥登录</summary>
    <label>租户管理密钥<input id="owner" type="password" autocomplete="off"></label>
    <button id="keyLogin" type="button" class="light">密钥登录</button>
  </details>
  <p class="hint">此浏览器保持登录 7 天，共用设备请在使用后退出。</p>
 </form>
 <form id="registerForm" hidden>
  <label>用户名<input id="signupName" autocomplete="username" placeholder="3–32 个字符" required></label>
  <p class="hint">汉字、英文字母、数字和 . _ -，首字符须为汉字、字母或数字。用户名就是账户 ID，全站唯一，英文不区分大小写，注册后固定。</p>
  <label>显示名称（选填）<input id="signupDisplay" autocomplete="nickname" placeholder="可以和别人重名"></label>
  <div id="newPasswords">
   <label>设置密码<input id="newPassword" type="password" autocomplete="new-password" placeholder="15–128 个字符"></label>
   <label>确认密码<input id="confirmPassword" type="password" autocomplete="new-password"></label>
  </div>
  <label class="check"><input id="keyOnly" type="checkbox">使用随机管理密钥代替密码</label>
  <p id="signupHint" class="hint">请妥善保存登录凭据，目前无法找回。</p>
  <button class="wide" id="signup" type="submit" disabled>注册新账户</button>
 </form>
</section>
<section id="account" hidden>
 <nav><div><h2 id="greeting"></h2><span id="handle" class="muted"></span></div><button class="light" id="logout">退出登录</button></nav>
 <div id="keyNotice" hidden><p>此密钥只显示一次，请立即保存。</p><code id="newKey"></code>
 <button class="light" id="hideKey">已保存，隐藏密钥</button></div>
 <details id="editProfile"><summary>编辑显示名称</summary>
  <form id="profileForm">
   <label>显示名称（选填）<input id="displayName" autocomplete="nickname" placeholder="最多 64 个字符"></label>
   <button id="saveProfile" type="submit">保存</button>
  </form>
 </details>
</section>`

export const passwordScript = String.raw`
const encode64=bytes=>btoa(String.fromCharCode(...new Uint8Array(bytes))).replaceAll('+','-').replaceAll('/','_').replaceAll('=','')
const hexString=bytes=>Array.from(new Uint8Array(bytes),n=>n.toString(16).padStart(2,'0')).join('')
async function derive(password,salt){
 if(!globalThis.crypto?.subtle)throw Error('密码模式需要 HTTPS 和支持 Web Crypto 的浏览器')
 if(!/^[a-f0-9]{32}$/.test(salt))throw Error('无效的密码参数')
 const bytes=new TextEncoder()
 const seed=await crypto.subtle.importKey('raw',bytes.encode(password.normalize('NFC')),'PBKDF2',false,['deriveBits'])
 const bits=await crypto.subtle.deriveBits({name:'PBKDF2',hash:'SHA-256',iterations:600000,
  salt:bytes.encode('agent-mail/tenant/v1/'+salt)},seed,256)
 return encode64(bits)
}
let session=null,signupOpen=false
function clearSecrets(){
 for(const id of ['owner','password','newPassword','confirmPassword','operator'])el(id).value=''
 el('keyNotice').hidden=true
 el('newKey').textContent=''
}
function setView(register){
 el('loginForm').hidden=register
 el('registerForm').hidden=!register
 el('signinTab').ariaPressed=String(!register)
 el('signupTab').ariaPressed=String(register)
 el('signup').disabled=!signupOpen
 el('signup').textContent=signupOpen?'注册新账户':'自注册已关闭'
 el('signupHint').textContent=signupOpen?'请妥善保存登录凭据，目前无法找回。':'此站点暂未开放自注册。已有账户请直接登录。'
}
function showSession(account){
 session=account
 clearSecrets()
 el('auth').hidden=!!account
 el('account').hidden=!account
 el('manageDevices').hidden=!account
 resetDevices(account)
 el('approve').disabled=!account||approved
 el('admin').hidden=!!account
 el('admin').open=false
 el('greeting').textContent=account?.displayName||account?.username||'我的账户'
 el('handle').textContent=account?.displayName?'@'+account.tenant:''
 el('displayName').value=account?.displayName||''
 el('editProfile').open=false
 if(!account){
  for(const id of ['tenant','signupName','signupDisplay','device'])el(id).value=''
  el('keyOptions').open=false
  el('keyOnly').checked=false
  el('newPasswords').hidden=false
  setView(false)
 }
}
async function signIn(useKey){
 const tenant=el('tenant').value.trim()
 if(!tenant)throw Error('请输入用户名')
 let key=el('owner').value.trim()
 if(useKey){
  if(!key)throw Error('请填写租户管理密钥')
 }else{
  const password=el('password').value
  if(!password)throw Error('请输入密码')
  const {salt}=await post('password-info',{tenant})
  key=await derive(password,salt)
 }
 if(tenant!==el('tenant').value.trim())throw Error('账户已变更，请重新登录')
 const account=await post('login',{tenant},key)
 showSession(account)
 show('已登录')
}
async function register(asOperator){
 const username=el('signupName').value.trim(),displayName=el('signupDisplay').value.trim()
 if(!username)throw Error('请先在注册页填写用户名')
 const body={username,displayName,signIn:true}
 if(!el('keyOnly').checked){
  const p=el('newPassword').value.normalize('NFC')
  if([...p].length<15||[...p].length>128||!p.trim())throw Error('请设置 15 至 128 个字符的密码')
  if(p!==el('confirmPassword').value.normalize('NFC'))throw Error('两次密码不一致')
  body.salt=hexString(crypto.getRandomValues(new Uint8Array(16)))
  const key=await derive(p,body.salt)
  body.verifier=hexString(await crypto.subtle.digest('SHA-256',new TextEncoder().encode(key)))
 }
 const data=await post('signup',body,asOperator?operatorKey():null)
 showSession({tenant:data.tenant,username:data.username,displayName:data.displayName})
 if(data.owner){
  el('keyNotice').hidden=false
  el('newKey').textContent=data.owner
 }
 show('注册成功。请保存用户名和登录凭据。')
}
async function saveProfile(){
 const displayName=el('displayName').value.trim()
 const data=await asOwner('profile',{displayName})
 session=data
 el('displayName').value=data.displayName
 el('greeting').textContent=data.displayName||data.tenant
 el('handle').textContent=data.displayName?'@'+data.tenant:''
 el('editProfile').open=false
 show('已保存显示名称。')
}
`

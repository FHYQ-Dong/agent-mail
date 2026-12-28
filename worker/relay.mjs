export const PAGE = 32
export const MAX_PACKET = 128 * 1024
const LIMIT = MAX_PACKET + 1024
const DEVICE = /^[0-9a-f]{32}$/
const UUID = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/

function response(status, body) {
  return Response.json(body, {status, headers: {'Cache-Control': 'no-store'}})
}

export function registry(secret) {
  const records = JSON.parse(secret)
  if (!records || Array.isArray(records) || typeof records !== 'object') throw Error('Invalid registry')
  const keys = new Map(), tenants = new Map()
  for (const [token, value] of Object.entries(records)) {
    const {tenant, device} = value
    if (!/^[A-Za-z0-9_-]{16,256}$/.test(token) ||
        typeof tenant !== 'string' || !tenant.trim() || tenant.length > 128 || /[\u0000-\u001f]/.test(tenant) ||
        typeof device !== 'string' || !DEVICE.test(device)) throw Error('Invalid device')
    keys.set(token, {tenant, device, admin: value.admin === true})
    if (!tenants.has(tenant)) tenants.set(tenant, new Set())
    tenants.get(tenant).add(device)
  }
  return {keys, tenants}
}

async function body(req, limit = LIMIT) {
  if (!req.body) return null
  const reader = req.body.getReader()
  const chunks = []
  let used = 0
  while (true) {
    const {done, value} = await reader.read()
    if (done) break
    if (value.byteLength > limit - used) {
      await reader.cancel()
      return null
    }
    chunks.push(value)
    used += value.byteLength
  }
  const data = new Uint8Array(used)
  let offset = 0
  for (const part of chunks) {
    data.set(part, offset)
    offset += part.byteLength
  }
  return JSON.parse(new TextDecoder('utf-8', {fatal: true}).decode(data))
}

async function inputJSON(req, limit = LIMIT) {
  if (req.headers.get('content-type')?.split(';')[0].trim().toLowerCase() !== 'application/json') {
    return response(415, {error: 'expected JSON'})
  }
  if (Number(req.headers.get('content-length')) > limit) return response(413, {error: 'too large'})
  try { return await body(req, limit) } catch { return response(400, {error: 'invalid JSON'}) }
}

async function envelope(input, fixed) {
  if (!input || Object.keys(input).sort().join(',') !== 'id,packet,to' ||
      typeof input.id !== 'string' || !UUID.test(input.id) ||
      typeof input.to !== 'string' || !DEVICE.test(input.to) ||
      typeof input.packet !== 'string' || !input.packet || input.packet.length > MAX_PACKET) {
    return response(400, {error: 'invalid envelope'})
  }
  const {id, to, packet} = input
  try {
    if (btoa(atob(packet)) !== packet) return response(400, {error: 'invalid base64'})
  } catch { return response(400, {error: 'invalid base64'}) }
  const bytes = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(packet))
  return {action: 'send', id, to, packet, staticRecipient: fixed.has(to),
    digest: btoa(String.fromCharCode(...new Uint8Array(bytes)))}
}

async function syncCommand(req, tenant, device, fixed) {
  const aware = req.headers.get('X-Agent-Mail-Presence') === '1'
  const input = await inputJSON(req, PAGE * LIMIT + (aware ? PAGE * 2048 : 0))
  if (input instanceof Response) return input
  const updates = aware && input && Object.hasOwn(input, 'presence') ? input.presence : []
  if (aware && input) delete input.presence
  if (!Array.isArray(updates) || updates.length > PAGE ||
      updates.some(m => typeof m?.packet !== 'string' || m.packet.length > 1800 || m.to === device) ||
      !input || Object.keys(input).sort().join(',') !== 'ack,device,pull,send,tenant' ||
      typeof input.pull !== 'boolean' || !Array.isArray(input.send) || input.send.length > PAGE ||
      !Array.isArray(input.ack) || input.ack.length > PAGE ||
      !input.ack.every(id => typeof id === 'string' && UUID.test(id))) {
    return response(400, {error:'invalid sync batch'})
  }
  // These fields are preconditions only. The bearer determines the actual queue.
  if (input.device !== device || input.tenant !== tenant) return response(403, {error:'wrong identity'})
  const send = await Promise.all(input.send.map(item => envelope(item, fixed)))
  const presence = await Promise.all(updates.map(item => envelope(item, fixed)))
  return [...send,...presence].find(item => item instanceof Response) ??
    {action:'sync', send, ack:input.ack, pull:input.pull, aware, presence}
}

export function recipients(command, result) {
  if (command.action === 'send' && result.status === 201) return [command.to]
  if (command.action === 'sync' && result.status === 200) {
    const targets = new Set(command.send.filter((_, i) => result.data.sent[i].status === 201).map(m => m.to))
    for (const id of result.notify ?? []) targets.add(id)
    return targets
  }
  return []
}

export const READY = JSON.stringify({type: 'ready'})
export const MAIL = JSON.stringify({type: 'mail'})

async function tokenDigest(token) {
  const bytes = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(token))
  return [...new Uint8Array(bytes)].map(b => b.toString(16).padStart(2, '0')).join('')
}

function publicCard(value, tenant) {
  return value && Object.keys(value).sort().join(',') === 'box,encryption,signing,tenant' &&
    value.tenant === tenant && value.box === '00000000-0000-0000-0000-000000000000' &&
    [value.encryption, value.signing].every(key => typeof key === 'string' && /^[A-Za-z0-9+/]{43}=$/.test(key))
}

async function pairing(req, tenant, owner, slot, dispatch) {
  let action, value
  if (req.method === 'GET') action = owner ? 'check' : 'collect'
  else if (req.method === 'DELETE' && owner) action = 'close'
  else if (req.method === 'PUT') {
    try { value = await body(req) } catch { return response(400, {error:'invalid JSON'}) }
    if (!owner && publicCard(value, tenant)) action = 'request'
    else if (owner && value && typeof value === 'object' && !Array.isArray(value) &&
             Object.keys(value).length === 0) action = 'offer'
    else if (owner && value && Object.keys(value).sort().join(',') === 'id,packet,sender' &&
             publicCard(value.sender, tenant) && typeof value.id === 'string' && UUID.test(value.id) &&
             typeof value.packet === 'string' && /^[A-Za-z0-9+/]{1,8192}={0,2}$/.test(value.packet)) action = 'publish'
    else return response(400, {error:'invalid handoff'})
  } else return response(405, {error:'invalid method'})
  const result = await dispatch(tenant, {action:'handoff', operation:action, owner, slot,
    payload:value ? JSON.stringify(value) : null})
  return response(result.status, result.data)
}

export async function route(req, devices, dispatch, subscribe) {
  const auth = /^Bearer ([A-Za-z0-9_-]{16,256})$/i.exec(req.headers.get('authorization') || '')
  const url = new URL(req.url)
  if (url.search) return response(400, {error: 'unexpected query'})
  const path = url.pathname
  if (path === '/v1/pairing') {
    const claim = auth && /^join1_([A-Za-z0-9_-]{1,64})_[A-Za-z0-9_-]{22}$/.exec(auth[1])
    if (!claim || !devices.tenants.has(claim[1])) return response(401, {error:'unauthorized'})
    return pairing(req, claim[1], null, await tokenDigest(auth[1]), dispatch)
  }
  let identity = auth && devices.keys.get(auth[1])
  if (!identity && auth) {
    // Routing hint only. A matching persisted digest is mandatory in that tenant.
    const match = /^am1_([A-Za-z0-9_-]{1,64})_[A-Za-z0-9_-]{43}$/.exec(auth[1])
    if (match && devices.tenants.has(match[1])) {
      const credential = await tokenDigest(auth[1])
      const found = await dispatch(match[1], {action:'identify', credential})
      if (found.status === 200 && !devices.tenants.get(match[1]).has(found.data.device)) {
        identity = {tenant:match[1], device:found.data.device, credential, pending:found.data.pending}
      }
    }
  }
  if (!identity) return response(401, {error: 'unauthorized'})
  const {tenant, device} = identity
  const slot = /^[/]v1[/]pairings[/]([0-9a-f]{64})$/.exec(path)
  if (slot && identity.admin) return pairing(req, tenant, device, slot[1], dispatch)
  if (req.method === 'GET' && path === '/v1/me') return response(200, {tenant, device})
  if (req.method === 'POST' && path === '/v1/activate' && identity.credential) {
    const result = await dispatch(tenant, {action:'activate', device, credential:identity.credential})
    return response(result.status, result.data)
  }
  if (identity.pending) return response(403, {error:'activation required'})
  if (req.method === 'GET' && path === '/v1/events') {
    if (req.headers.get('upgrade')?.toLowerCase() !== 'websocket') {
      return response(426, {error: 'websocket required'})
    }
    return subscribe(tenant, device, identity.credential)
  }
  if (req.method === 'GET' && path === '/v1/devices') {
    if (!identity.admin) return response(403, {error:'administrator required'})
    const fixed = devices.tenants.get(tenant)
    const result = await dispatch(tenant, {action:'members'})
    const entries = Array.from(fixed, device => ({device, state:'static'}))
    for (const member of result.data.members) {
      if (!fixed.has(member.device)) entries.push(member)
    }
    return response(200, {members:entries})
  }
  const member = /^[/]v1[/]devices[/]([0-9a-f]{32})$/.exec(path)
  if (member && ['PUT','DELETE'].includes(req.method)) {
    if (!identity.admin) return response(403, {error:'administrator required'})
    const target = member[1]
    if (devices.tenants.get(tenant).has(target)) return response(409, {error:'static device'})
    const change = {action:'revoke', target}
    if (req.method === 'PUT') {
      let input
      try { input = await body(req) } catch { return response(400, {error:'invalid registration'}) }
      if (!input || Object.keys(input).join() !== 'digest' ||
          typeof input.digest !== 'string' || !/^[0-9a-f]{64}$/.test(input.digest)) {
        return response(400, {error:'invalid registration'})
      }
      change.action = 'enroll'
      change.digest = input.digest
    }
    const result = await dispatch(tenant, change)
    return response(result.status, result.data)
  }
  let command
  if (req.method === 'POST' && path === '/v1/sync') {
    command = await syncCommand(req, tenant, device, devices.tenants.get(tenant))
    if (command instanceof Response) return command
  } else if (req.method === 'POST' && path === '/v1/messages') {
    const input = await inputJSON(req)
    if (input instanceof Response) return input
    command = await envelope(input, devices.tenants.get(tenant))
    if (command instanceof Response) return command
  } else if (req.method === 'GET' && path === '/v1/messages') {
    command = {action: 'list'}
  } else if (req.method === 'DELETE' && path.startsWith('/v1/messages/') && UUID.test(path.slice(13))) {
    command = {action: 'ack', id: path.slice(13)}
  } else return response(404, {error: 'not found'})
  const {status, data} = await dispatch(tenant, {device, credential:identity.credential, ...command})
  return response(status, data)
}

// Both the local simulator and Durable Object run these statements in one synchronous transaction.
export function schema(sql) {
  sql('CREATE TABLE IF NOT EXISTS presence (tenant TEXT, recipient TEXT, sender TEXT, id TEXT, packet TEXT, expires INTEGER, PRIMARY KEY(tenant,recipient,sender))')
  sql('CREATE TABLE IF NOT EXISTS handoffs (tenant TEXT, slot TEXT, owner TEXT, expires INTEGER, card TEXT, envelope TEXT, PRIMARY KEY(tenant,slot))')
  sql('CREATE TABLE IF NOT EXISTS invitations (tenant TEXT, device TEXT, expires INTEGER, PRIMARY KEY(tenant,device))')
  sql('CREATE TABLE IF NOT EXISTS members (tenant TEXT, device TEXT, digest TEXT NOT NULL, PRIMARY KEY(tenant,device), UNIQUE(tenant,digest))')
  sql('CREATE TABLE IF NOT EXISTS deliveries (seq INTEGER PRIMARY KEY, tenant TEXT NOT NULL, recipient TEXT NOT NULL, id TEXT NOT NULL, sender TEXT NOT NULL, digest TEXT NOT NULL, packet TEXT, UNIQUE(tenant,recipient,id))')
  sql('CREATE INDEX IF NOT EXISTS pending ON deliveries(tenant, recipient, seq) WHERE packet IS NOT NULL')
}

export function queue(sql, tenant, command, now = Date.now()) {
  const {action, device, to, id, packet, digest} = command
  if (action === 'handoff') return handoff(sql, tenant, command, now)
  if (action === 'members') {
    const members = sql('SELECT m.device,i.expires FROM members m LEFT JOIN invitations i USING(tenant,device) WHERE m.tenant=? ORDER BY m.device', tenant)
      .map(({device, expires}) => expires === null ? {device, state:'active'} :
        {device, state:expires <= now ? 'expired' : 'pending', expires})
    return {status:200, data:{members}}
  }
  if (action === 'enroll') {
    sql('DELETE FROM members WHERE tenant=? AND device IN (SELECT device FROM invitations WHERE tenant=? AND expires<=?)', tenant, tenant, now)
    sql('DELETE FROM invitations WHERE tenant=? AND expires<=?', tenant, now)
    const [prior] = sql('SELECT device,digest FROM members WHERE tenant=? AND (device=? OR digest=?)', tenant, command.target, digest)
    if (prior) {
      if (prior.device === command.target && prior.digest === digest) return {status:200,data:{device:command.target}}
      return {status:409,data:{error:'already registered'}}
    }
    if (sql('SELECT count(*) AS n FROM members WHERE tenant=?', tenant)[0].n >= 256) {
      return {status:429,data:{error:'member capacity reached'}}
    }
    sql('INSERT INTO members VALUES(?,?,?)', tenant, command.target, digest)
    sql('INSERT INTO invitations VALUES(?,?,?)', tenant, command.target, now + 600000)
    return {status:201,data:{device:command.target}}
  }
  if (action === 'revoke') {
    sql('DELETE FROM presence WHERE tenant=? AND (recipient=? OR sender=?)', tenant, command.target, command.target)
    sql('DELETE FROM invitations WHERE tenant=? AND device=?', tenant, command.target)
    sql('DELETE FROM members WHERE tenant=? AND device=?', tenant, command.target)
    return {status:200,data:{device:command.target}}
  }
  if (action === 'identify' || command.credential) {
    const [member] = sql('SELECT device FROM members WHERE tenant=? AND digest=?', tenant, command.credential)
    if (!member || (device && member.device !== device)) return {status:401,data:{error:'unauthorized'}}
    const [invitation] = sql('SELECT expires FROM invitations WHERE tenant=? AND device=?', tenant, member.device)
    if (invitation && invitation.expires <= now) return {status:401,data:{error:'expired'}}
    if (action === 'activate') {
      sql('DELETE FROM invitations WHERE tenant=? AND device=?', tenant, device)
      return {status:200,data:{device}}
    }
    if (action === 'identify') return {status:200,data:{...member,pending:Boolean(invitation)}}
    if (invitation) return {status:403,data:{error:'activation required'}}
  }
  if (action === 'sync') {
    // Reuse all per-message checks inside this transaction. A full or revoked
    // destination must not prevent receipt from other peers.
    const run = item => queue(sql, tenant, {...item, device}, now)
    const acked = command.ack.map(id => ({id, status:run({action:'ack', id}).status}))
    const sent = command.send.map(item => ({id:item.id, status:run(item).status}))
    const messages = command.pull ? run({action:'list'}).data.messages : []
    const data = {tenant, device, sent, acked, messages}
    if (!command.aware || !command.pull) return {status:200, data}
    const notify = []
    sql('DELETE FROM presence WHERE tenant=? AND expires<=?', tenant, now)
    for (const m of command.presence) {
      if (!m.staticRecipient && !sql('SELECT 1 FROM members WHERE tenant=? AND device=?', tenant, m.to).length) continue
      sql('INSERT OR REPLACE INTO presence VALUES(?,?,?,?,?,?)', tenant, m.to, device, m.id, m.packet, now + 90000)
      notify.push(m.to)
    }
    data.presence = sql('SELECT sender AS "from",id,packet FROM presence WHERE tenant=? AND recipient=? ORDER BY expires DESC LIMIT ?', tenant, device, PAGE)
    return {status:200, data, notify}
  }
  if (action === 'send' && !command.staticRecipient &&
      !sql('SELECT 1 FROM members m LEFT JOIN invitations i USING(tenant,device) WHERE m.tenant=? AND m.device=? AND (i.expires IS NULL OR i.expires>?)', tenant, to, now).length) {
    return {status:404,data:{error:'unknown device'}}
  }
  if (action === 'list') {
    const messages = sql('SELECT sender AS "from", recipient AS "to", id, packet FROM deliveries WHERE tenant=? AND recipient=? AND packet IS NOT NULL ORDER BY seq LIMIT ?', tenant, device, PAGE)
    return {status: 200, data: {messages}}
  }
  if (action !== 'send' && action !== 'ack') throw Error('Unknown queue operation')
  const recipient = action === 'send' ? to : device
  const [prior] = sql('SELECT sender, digest, packet IS NULL AS done FROM deliveries WHERE tenant=? AND recipient=? AND id=?', tenant, recipient, id)
  if (action === 'ack') {
    if (!prior) return {status: 404, data: {error: 'not found'}}
    if (!prior.done) sql('UPDATE deliveries SET packet=NULL WHERE tenant=? AND recipient=? AND id=?', tenant, device, id)
    return {status: 200, data: {id, acknowledged: true}}
  }
  if (prior) {
    if (prior.sender !== device || prior.digest !== digest) return {status: 409, data: {error: 'conflicting delivery'}}
    return {status: 200, data: {id, duplicate: true, acknowledged: Boolean(prior.done)}}
  }
  const [count] = sql('SELECT count(*) AS n FROM deliveries WHERE tenant=? AND recipient=? AND packet IS NOT NULL', tenant, to)
  if (count.n >= 256) return {status: 429, data: {error: 'inbox full'}}
  const [total] = sql('SELECT count(*) AS n FROM deliveries WHERE tenant=?', tenant)
  if (total.n >= 10000) return {status: 429, data: {error: 'tenant capacity reached'}}
  sql('INSERT INTO deliveries(tenant,recipient,id,sender,digest,packet) VALUES(?,?,?,?,?,?)', tenant, to, id, device, digest, packet)
  return {status: 201, data: {id, duplicate: false, acknowledged: false}}
}

// Invites share a single public card and a sealed reply. A claim never grants mailbox access.
function handoff(sql, tenant, command, now) {
  const {operation, owner, slot, payload} = command
  const [row] = sql('SELECT owner,expires,card,envelope FROM handoffs WHERE tenant=? AND slot=?', tenant, slot)
  const missing = {status:404, data:{error:'unknown or expired handoff'}}
  const conflict = {status:409, data:{error:'handoff already bound'}}
  const ok = {status:200, data:{accepted:true}}
  if (operation === 'offer') {
    if (row) return conflict
    sql('DELETE FROM handoffs WHERE tenant=? AND expires<=?', tenant, now)
    if (sql('SELECT count(*) AS n FROM handoffs WHERE tenant=?', tenant)[0].n >= 8) {
      return {status:429, data:{error:'too many pending handoffs'}}
    }
    sql('INSERT INTO handoffs(tenant,slot,owner,expires) VALUES(?,?,?,?)', tenant, slot, owner, now + 300000)
    return {status:201, data:{expires:now + 300000}}
  }
  if (!row || row.expires <= now || (owner && owner !== row.owner)) return missing
  if (operation === 'request') {
    if (row.card) return row.card === payload ? ok : conflict
    sql('UPDATE handoffs SET card=? WHERE tenant=? AND slot=?', payload, tenant, slot)
    return ok
  }
  if (operation === 'check') return {status:200, data:{card:JSON.parse(row.card)}}
  if (operation === 'collect') return {status:200, data:{envelope:JSON.parse(row.envelope)}}
  if (operation === 'publish') {
    if (!row.card) return conflict
    if (row.envelope) return row.envelope === payload ? ok : conflict
    sql('UPDATE handoffs SET envelope=? WHERE tenant=? AND slot=?', payload, tenant, slot)
    return ok
  }
  if (operation === 'close') {
    sql('DELETE FROM handoffs WHERE tenant=? AND slot=?', tenant, slot)
    return ok
  }
  throw Error('Unexpected handoff operation')
}

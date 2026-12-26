import { DurableObject } from 'cloudflare:workers'
import { MAIL, READY, schema, queue, recipients } from './relay.mjs'

export class TenantQueue extends DurableObject {
  constructor(ctx, env) {
    super(ctx, env)
    this.sql = (query, ...args) => ctx.storage.sql.exec(query, ...args).toArray()
    schema(this.sql)
  }

  receive(tenant, command) {
    const result = this.ctx.storage.transactionSync(() => queue(this.sql, tenant, command))
    if (command.action === 'revoke' && result.status === 200) {
      for (const socket of this.ctx.getWebSockets(command.target)) {
        try { socket.close(1008, 'device revoked') } catch { /* already disconnected */ }
      }
    }
    for (const target of recipients(command, result)) {
      for (const socket of this.ctx.getWebSockets(target)) {
        try { socket.send(MAIL) } catch { /* Disconnected devices catch up via HTTP. */ }
      }
    }
    return result
  }

  // Only the authenticated Worker constructs this internal URL.
  fetch(request) {
    const device = new URL(request.url).pathname.slice(1)
    const credential = request.headers.get('X-Member')
    if (credential) {
      const tenant = request.headers.get('X-Tenant')
      const result = queue(this.sql, tenant, {action:'identify', credential, device})
      if (result.status !== 200) return new Response(null, {status:401})
    }
    const [client, server] = Object.values(new WebSocketPair())
    this.ctx.acceptWebSocket(server, [device])
    server.send(READY)
    return new Response(null, {status: 101, webSocket: client})
  }

  webSocketMessage(socket) { socket.close(1008, 'receive only') }
  webSocketClose(socket) { socket.close(1000) }
  webSocketError(socket) { socket.close(1011) }
}

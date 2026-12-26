import { Database } from 'bun:sqlite'
import { MAIL, READY, registry, route, schema, queue, recipients } from './relay.mjs'

const topic = (tenant, device) => JSON.stringify([tenant, device])

export function local(secret, file = ':memory:') {
  const devices = registry(secret)
  const connections = new Map()
  const db = new Database(file)
  const sql = (query, ...args) => db.query(query).all(...args)
  schema(sql)
  const transaction = db.transaction((tenant, command) => queue(sql, tenant, command))
  return {
    fetch(req, server) {
      return route(req, devices, (tenant, command) => {
        const result = transaction.immediate(tenant, command)
        if (command.action === 'revoke' && result.status === 200) {
          for (const socket of connections.get(topic(tenant, command.target)) || []) {
            socket.close(1008, 'device revoked')
          }
        }
        for (const target of recipients(command, result)) {
          try { server?.publish(topic(tenant, target), MAIL) } catch { /* HTTP remains authoritative. */ }
        }
        return result
      }, (tenant, device, credential) => {
        if (credential && transaction.immediate(tenant, {action:'identify', device, credential}).status !== 200) {
          return new Response(null, {status:401})
        }
        if (!server?.upgrade(req, {data: topic(tenant, device)})) return new Response(null, {status: 400})
      })
    },
    websocket: {
      open(socket) {
        if (!connections.has(socket.data)) connections.set(socket.data, new Set())
        connections.get(socket.data).add(socket)
        socket.subscribe(socket.data)
        socket.send(READY)
      },
      close(socket) {
        const sockets = connections.get(socket.data)
        sockets?.delete(socket)
        if (!sockets?.size) connections.delete(socket.data)
      },
      message(socket) { socket.close(1008, 'receive only') }
    },
    close: () => db.close()
  }
}

if (import.meta.main) {
  const service = local(process.env.AGENT_MAIL_DEVICES, process.env.AGENT_MAIL_PATH)
  const server = Bun.serve({
    hostname: '127.0.0.1', port: Number(process.env.PORT || 0),
    fetch: service.fetch,
    websocket: service.websocket,
    error: () => Response.json({error:'relay unavailable'}, {status:503})
  })
  console.log('http://127.0.0.1:' + server.port)
}

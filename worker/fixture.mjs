// Local synthetic credentials only. Never deployed.
import {TenantQueue} from './queue.mjs'
import {registry,route} from './relay.mjs'
export {TenantQueue}
export default {
  async fetch(request, env) {
    try {
      return await route(request, registry(env.AGENT_MAIL_DEVICES),
        (tenant, command) => env.MAILBOXES.getByName(tenant).receive(tenant, command),
        (tenant, device, credential) => env.MAILBOXES.getByName(tenant).fetch(
          'https://mail.internal/' + device, {headers: {Upgrade: 'websocket',
            ...(credential ? {'X-Member':credential, 'X-Tenant':tenant} : {})}}))
    } catch {
      return Response.json({error: 'relay unavailable'}, {status: 503, headers: {'Cache-Control':'no-store'}})
    }
  }
}

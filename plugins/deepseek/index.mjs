import { basename, join, dirname, isAbsolute } from 'node:path'
import { pathToFileURL } from 'node:url'
import { install, start } from './bridge.mjs'

export const name = 'agent-mail'
export const inject = ['agents', 'tools']

async function api(pkg) {
  if (!process.versions.electron) return import('@deepseek-ai/' + pkg)
  const file = join(dirname(process.execPath), 'resources', 'app.asar', 'dsh',
    'node_modules', '@deepseek-ai', pkg, 'lib', 'index.js')
  return import(pathToFileURL(file).href)
}

export async function apply(ctx, config = {}) {
  // Keep profile bindings private to this plugin instance. Never rewrite the
  // process environment or switch an existing channel to a different agent.
  const database = config.database ?? process.env.AGENT_MAIL_DATABASE
  const multi = config.autoBind === true || config.wakeSessions !== undefined
  const session = config.session ?? (multi ? undefined : process.env.AGENT_MAIL_DSH_SESSION)
  const binary = config.binary ?? process.env.AGENT_MAIL_BIN
  if (!database || !isAbsolute(database)) {
    throw Error('Missing Agent Mail binding')
  }
  if (binary !== undefined && (!isAbsolute(binary) || basename(database) !== 'agent-mail.sqlite3')) {
    throw Error('Native channel requires an absolute binary and a database named agent-mail.sqlite3')
  }
  const [{defineTool}, {createUserMessage}] = await Promise.all([api('dsh-tools'), api('dsh-llm')])
  const limit = config.maxWakes ?? process.env.AGENT_MAIL_DSH_MAX_WAKES
  install(ctx, session, database, defineTool, createUserMessage, limit === undefined ? 8 : Number(limit),
    (db, id, deliver) => start(db, id, deliver, binary),
    { autoBind: config.autoBind, wakeSessions: config.wakeSessions })
  console.error('[agent-mail] DSH plugin loaded')
}

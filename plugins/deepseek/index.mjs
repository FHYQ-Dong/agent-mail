import { join, dirname, isAbsolute } from 'node:path'
import { pathToFileURL } from 'node:url'
import { install } from './bridge.mjs'

export const name = 'agent-mail'
export const inject = ['agents', 'tools']

async function api(pkg) {
  if (!process.versions.electron) return import('@deepseek-ai/' + pkg)
  const file = join(dirname(process.execPath), 'resources', 'app.asar', 'dsh',
    'node_modules', '@deepseek-ai', pkg, 'lib', 'index.js')
  return import(pathToFileURL(file).href)
}

export async function apply(ctx) {
  const database = process.env.AGENT_MAIL_DATABASE
  const session = process.env.AGENT_MAIL_DSH_SESSION
  if (!session || !database || !isAbsolute(database)) throw Error('Missing Agent Mail binding')
  const [{defineTool}, {createUserMessage}] = await Promise.all([api('dsh-tools'), api('dsh-llm')])
  const limit = process.env.AGENT_MAIL_DSH_MAX_WAKES
  install(ctx, session, database, defineTool, createUserMessage, limit === undefined ? 8 : Number(limit))
  console.error('[agent-mail] DSH plugin loaded')
}

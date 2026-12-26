import {runInNewContext} from 'node:vm'
import {page} from './portal-page.mjs'

// Tiny DOM adapter for the nonce-protected inline script. Deliberately provides
// neither localStorage nor sessionStorage to the page.
export async function portal(fetch,hash='',confirm=()=>true){
 const html=page('test')
 const fields=Object.fromEntries([...html.matchAll(/ id="(\w+)"/g)].map(m=>[
  m[1],{value:'',setAttribute(k,v){this[k]=v}}
 ]))
 const location={origin:'https://example.org',hash}
 runInNewContext(html.match(/<script nonce="test">([\s\S]*)<\/script>/)[1],{
  document:{getElementById:id=>fields[id]},location,
  history:{replaceState:()=>{location.hash=''}},fetch,confirm,crypto,TextEncoder,btoa
 })
 await new Promise(resolve=>setTimeout(resolve,0))
 return {fields,location}
}

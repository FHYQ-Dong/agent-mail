import {runInNewContext} from 'node:vm'
import {page} from './portal-page.mjs'

// Tiny DOM adapter for the nonce-protected inline script. Deliberately provides
// neither localStorage nor sessionStorage to the page.
export async function portal(fetch,hash='',confirm=()=>true){
 const html=page('test')
 const element=tagName=>({
  tagName,value:'',children:[],setAttribute(k,v){this[k]=v},
  append(...items){this.children.push(...items)},
  replaceChildren(...items){this.children=items},
  showModal(){this.open=true},close(){this.open=false},select(){},focus(){}
 })
 const fields=Object.fromEntries([...html.matchAll(/<(\w+)[^>]* id="(\w+)"/g)].map(m=>[m[2],element(m[1])]))
 const location={origin:'https://example.org',hash}
 runInNewContext(html.match(/<script nonce="test">([\s\S]*)<\/script>/)[1],{
  document:{getElementById:id=>fields[id],createElement:element},location,
  history:{replaceState:()=>{location.hash=''}},fetch,confirm,crypto,TextEncoder,btoa
 })
 await new Promise(resolve=>setTimeout(resolve,0))
 return {fields,location}
}

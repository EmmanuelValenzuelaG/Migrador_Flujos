import { test, afterEach } from 'node:test'
import assert from 'node:assert/strict'
import { api, ApiError } from '../src/api.js'
const realFetch = globalThis.fetch
afterEach(() => { globalThis.fetch = realFetch; delete globalThis.location })
test('deduplica solicitudes simultáneas', async () => {
  let calls=0
  globalThis.fetch=async()=>{calls++;await new Promise(r=>setTimeout(r,20));return new Response('{"ok":true}')}
  const [a,b]=await Promise.all([api('/test',{}, {dedupe:true}),api('/test',{}, {dedupe:true})])
  assert.equal(calls,1);assert.deepEqual(a,b)
})
test('PAT vencido no cierra la sesión Oracle',async()=>{
  globalThis.location={href:'/'}
  globalThis.fetch=async()=>new Response('{"ok":false,"error":"PAT vencido"}',{status:401})
  await assert.rejects(api('/test'),e=>e instanceof ApiError && e.status===401)
  assert.equal(location.href,'/')
})
test('sesión de aplicación vencida redirige a login',async()=>{
  globalThis.location={href:'/'}
  globalThis.fetch=async()=>new Response('{"ok":false}',{status:401,headers:{'X-App-Session-Expired':'1'}})
  await assert.rejects(api('/test'));assert.equal(location.href,'/login')
})
test('señal ya cancelada cancela fetch',async()=>{
  const c=new AbortController();c.abort()
  globalThis.fetch=async(_path,options)=>{assert.equal(options.signal.aborted,true);throw new DOMException('aborted','AbortError')}
  await assert.rejects(api('/test',{}, {signal:c.signal}),e=>e.message.includes('cancelada'))
})
test('timeout informa que hay que comprobar resultado antes de repetir',async()=>{
  globalThis.fetch=async(_path,options)=>new Promise((_resolve,reject)=>options.signal.addEventListener('abort',()=>reject(new DOMException('aborted','AbortError'))))
  await assert.rejects(api('/test',{}, {timeout:5}),e=>e.message.includes('Comprueba el estado'))
})
test('error HTTP no JSON se reporta sin perder estado',async()=>{
  globalThis.fetch=async()=>new Response('Servicio caído',{status:503})
  await assert.rejects(api('/test'),e=>e.status===503&&e.message==='Servicio caído')
})

test('ruta de preferencias ausente indica revisar la versión sin mostrar HTML',async()=>{
  globalThis.fetch=async()=>new Response('<!doctype html><h1>Not Found</h1>',{status:404})
  await assert.rejects(api('/api/preferences'),e=>e.status===404&&e.kind==='INSTALLATION_ERROR'&&!e.message.includes('<')&&e.message.includes('instancia anterior'))
})
test('página HTML de error no se imprime como mensaje de aplicación',async()=>{
  globalThis.fetch=async()=>new Response('<!doctype html><h1>Server Error</h1>',{status:502})
  await assert.rejects(api('/another'),e=>e.status===502&&!e.message.includes('<'))
})

import { test, expect } from '@playwright/test'
const appURL='/static/vue/index.html'
const admin={username:'Pruebas',is_admin:true,perms:['migracion','fuentes','libros']}
async function mockAPIs(page,{user=admin,permissionsDelay=0,failInspection=false,onlyGroups=false}={}){
  await page.route('**/api/**',async route=>{
    const path=new URL(route.request().url()).pathname
    const body=route.request().postDataJSON()||{}
    let data={ok:true}
    if(path==='/api/me')data.user=user
    else if(path==='/api/connect')Object.assign(data,{flows:['Flujo A','Flujo B'],projects:['Producción','Salidas']})
    else if(path==='/api/projects')data.projects=['Producción','Salidas']
    else if(path==='/api/dest_users'||path==='/api/perm_users')data.users=[{id:'u1',name:'Origen'},{id:'u2',name:'Destino'}]
    else if(path==='/api/content_permissions'){
      if(permissionsDelay)await new Promise(r=>setTimeout(r,body.id==='Flujo A'?permissionsDelay:10))
      if(failInspection)return route.fulfill({status:502,json:{ok:false,error:'Tableau no disponible'}})
      Object.assign(data,{description:`Descripción de ${body.id}`,permissions:[],viewers:[{name:'Origen',via:'Grupo'}]})
    }
    else if(path==='/api/detect_excel')data.excel_connections=[]
    else if(path==='/api/check_datasources')Object.assign(data,{refs:[],all_datasources:[]})
    else if(path==='/api/ds/list'||path==='/api/wb/list')data.items=[{id:'source',name:'Contenido'}]
    else if(path==='/api/migrate')Object.assign(data,body.dry_run?{dry_run:true,simulation_token:'test-token',logs:[]}:{flow:body.flow,state:'COMPLETED',logs:[]})
    else if(path==='/api/perm/preview')Object.assign(data,{new:onlyGroups?0:1,groups:1,existing:0,items:[],group_preview:[]})
    else if(path==='/api/perm/apply')Object.assign(data,{added:0,groups:1,skipped:0,errors:0,state:'COMPLETED',failures:[]})
    else if(path==='/api/admin/users')Object.assign(data,{users:[],modules:[]})
    else if(path==='/api/admin/env')Object.assign(data,{schema:[],values:{}})
    await route.fulfill({json:data})
  })
}
async function choose(page,placeholder,label){await page.locator('.select-trigger').filter({hasText:placeholder}).first().click();await page.locator('.select-option').filter({hasText:label}).first().click()}
async function selectFlow(page){await choose(page,'Seleccionar flujo…','Flujo A');await choose(page,'Elegir carpeta…','Producción');await choose(page,'Elegir carpeta…','Salidas');await expect(page.getByRole('button',{name:'Simular',exact:true})).toBeEnabled()}

test('login funciona sin recursos externos y recupera errores de red',async({page})=>{
  const external=[];page.on('request',r=>{if(!r.url().startsWith('http://127.0.0.1:55481'))external.push(r.url())})
  await page.route('**/api/login',route=>route.abort('failed'))
  await page.goto('/login');await page.getByLabel('Correo o usuario').fill('test@example.invalid');await page.getByLabel('Clave',{exact:true}).fill('test');await page.getByRole('button',{name:'Ingresar'}).click()
  await expect(page.getByRole('alert')).toBeVisible();await expect(page.getByRole('button',{name:'Ingresar'})).toBeEnabled();expect(external).toEqual([])
})
test('flujo completo de simulación y publicación; no promueve acceso por grupos',async({page})=>{
  const errors=[];page.on('pageerror',e=>errors.push(e.message));await mockAPIs(page);await page.goto(appURL);await selectFlow(page)
  const simulate=page.waitForRequest(r=>r.url().endsWith('/api/migrate'))
  await page.getByRole('button',{name:'Simular',exact:true}).click();expect((await simulate).postDataJSON().viewers).toEqual([])
  const publish=page.getByRole('button',{name:'Traspasar a Producción'});await expect(publish).toBeEnabled();await publish.scrollIntoViewIfNeeded();await page.screenshot({path:'../../ui-desktop.png'})
  page.on('dialog',d=>d.accept());const request=page.waitForRequest(r=>r.url().endsWith('/api/migrate')&&!r.postDataJSON().dry_run)
  await publish.click();expect((await request).postDataJSON().simulation_token).toBe('test-token');await expect(page.getByRole('button',{name:'Seleccionar flujo…'})).toBeVisible();expect(errors).toEqual([])
})
test('cambiar una nota exige simular nuevamente',async({page})=>{
  await mockAPIs(page);await page.goto(appURL);await selectFlow(page);await page.getByRole('button',{name:'Simular',exact:true}).click();const publish=page.getByRole('button',{name:'Traspasar a Producción'});await expect(publish).toBeEnabled();await page.getByPlaceholder('Motivo del paso a producción…').fill('Cambio posterior');await expect(publish).toBeDisabled()
})
test('una inspección fallida bloquea simular y publicar',async({page})=>{
  await mockAPIs(page,{failInspection:true});await page.goto(appURL);await choose(page,'Seleccionar flujo…','Flujo A');await choose(page,'Elegir carpeta…','Producción');await choose(page,'Elegir carpeta…','Salidas');await expect(page.getByRole('button',{name:'Simular',exact:true})).toBeDisabled();await expect(page.getByRole('alert')).toContainText('No se pudo validar')
})
test('respuestas antiguas no sustituyen la selección nueva',async({page})=>{
  await mockAPIs(page,{permissionsDelay:450});await page.goto(appURL);await choose(page,'Seleccionar flujo…','Flujo A');await page.getByRole('button',{name:'Flujo A',exact:true}).click();await page.getByRole('option',{name:'Flujo B',exact:true}).click();await expect(page.locator('.description-preview').first()).toContainText('Descripción de Flujo B');await page.waitForTimeout(500);await expect(page.locator('.description-preview').first()).toContainText('Descripción de Flujo B')
})
test('usuario sin roles no recibe panel de migración',async({page})=>{
  await mockAPIs(page,{user:{username:'Sin roles',is_admin:false,perms:[]}});await page.goto(appURL);await expect(page.getByRole('heading',{name:'Sin módulos autorizados'})).toBeVisible();await expect(page.getByRole('button',{name:'Traspasar a Producción'})).toHaveCount(0)
})
test('copiar solo grupos aplica aunque no haya permisos directos nuevos',async({page})=>{
  await mockAPIs(page,{onlyGroups:true});await page.goto(appURL);await page.getByRole('button',{name:'Copiar permisos',exact:true}).click();await choose(page,'Buscar usuario origen…','Origen');await choose(page,'Seleccionar destinos…','Destino');await page.keyboard.press('Escape');await page.getByRole('button',{name:'Previsualizar copia'}).click();const apply=page.getByRole('button',{name:'Aplicar permisos',exact:true});await expect(apply).toBeEnabled();page.on('dialog',d=>d.accept());const request=page.waitForRequest(r=>r.url().endsWith('/api/perm/apply'));await apply.click();expect((await request).postDataJSON().copy_groups).toBe(true)
})
test('pantalla móvil sin desbordamiento horizontal',async({page})=>{
  await page.setViewportSize({width:390,height:844});await mockAPIs(page);await page.goto(appURL);await expect(page.getByRole('heading',{name:'Migración de flujos'})).toBeVisible();expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);await page.screenshot({path:'../../ui-mobile.png',fullPage:true})
})

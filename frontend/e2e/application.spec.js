import { test, expect } from '@playwright/test'
const appURL='/static/vue/index.html'
const admin={username:'Pruebas',is_admin:true,perms:['migracion','fuentes','libros']}
async function mockAPIs(page,{user=admin,permissionsDelay=0,failInspection=false,onlyGroups=false,preferenceStore=new Map(),failPreferenceSave=false}={}){
  await page.route('**/api/**',async route=>{
    const path=new URL(route.request().url()).pathname
    const body=route.request().postDataJSON()||{}
    let data={ok:true}
    if(path==='/api/preferences'){
      const key=user.id || user.username
      if(route.request().method()==='POST'){
        if(failPreferenceSave)return route.fulfill({status:503,json:{ok:false,error:'No se pudo guardar el tema'}})
        preferenceStore.set(key,body.theme)
      }
      data.theme=preferenceStore.get(key)||'light'
    }
    else if(path==='/api/me')data.user=user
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
  const publish=page.getByRole('button',{name:'Traspasar a Producción'});await expect(publish).toBeEnabled();await publish.scrollIntoViewIfNeeded();await page.screenshot({path:'../../ui-pf-desktop-flow.png'})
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
  await page.setViewportSize({width:390,height:844});await mockAPIs(page);await page.goto(appURL);await expect(page.getByRole('heading',{name:'Migración de flujos'})).toBeVisible();expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);await page.screenshot({path:'../../ui-pf-mobile.png',fullPage:true})
})


test('identidad PF local, consola desplegable y navegación responsive',async({page})=>{
  const external=[]; page.on('request',r=>{if(!r.url().startsWith('http://127.0.0.1:55481'))external.push(r.url())})
  await page.setViewportSize({width:1440,height:1000});
  await page.goto('/login'); await expect(page.getByRole('img',{name:'PF Alimentos'}).filter({visible:true}).first()).toBeVisible();
  await expect.poll(()=>page.locator('.login-brand img').evaluate(x=>x.complete&&x.naturalWidth>0)).toBe(true);
  await page.screenshot({path:'../../ui-pf-login.png'});
  await page.setViewportSize({width:1440,height:1250}); await mockAPIs(page); await page.goto(appURL); await selectFlow(page);
  await expect(page.getByRole('img',{name:'PF Alimentos'}).filter({visible:true}).first()).toBeVisible();
  await expect.poll(()=>page.locator('.brand-logo img').evaluate(x=>x.complete&&x.naturalWidth>0)).toBe(true);
  await page.getByRole('button',{name:'Simular',exact:true}).click();
  await expect(page.getByRole('button',{name:'Traspasar a Producción'})).toBeEnabled();
  await page.evaluate(()=>document.fonts.ready); await page.evaluate(()=>window.scrollTo(0,0)); await page.screenshot({path:'../../ui-pf-desktop.png',fullPage:true});
  const activity=page.getByRole('button',{name:/Actividad/}); await expect(activity).toHaveAttribute('aria-expanded','false');
  await activity.click(); await expect(activity).toHaveAttribute('aria-expanded','true'); await expect(page.locator('#console')).toBeVisible();
  await activity.click(); await expect(page.locator('#console')).toHaveCount(0);
  await page.getByRole('button',{name:'Contraer',exact:true}).click(); await expect(page.locator('.app-shell')).toHaveClass(/collapsed/);
  await page.setViewportSize({width:390,height:844}); await page.getByRole('button',{name:'Abrir navegación'}).click();
  await expect(page.locator('.app-sidebar')).toHaveClass(/mobileOpen/); await expect(page.getByRole('img',{name:'PF Alimentos'}).filter({visible:true}).first()).toBeVisible();
  await page.getByRole('button',{name:'Cerrar navegación'}).click();
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
  await page.evaluate(()=>window.scrollTo(0,0)); await page.screenshot({path:'../../ui-pf-mobile-flow.png',fullPage:true});
  expect(external).toEqual([]);
})


test('tema oscuro guardado y recuperado al recargar',async({page})=>{
  const store=new Map(); await mockAPIs(page,{preferenceStore:store,user:{...admin,id:1}});
  await page.setViewportSize({width:1440,height:1250}); await page.goto(appURL);
  const dark=page.getByRole('button',{name:'Tema oscuro',exact:true});
  await expect(dark).toBeEnabled(); await dark.click();
  await expect(page.locator('html')).toHaveAttribute('data-theme','dark');
  await expect(dark).toBeEnabled(); expect(store.get(1)).toBe('dark');
  await page.reload(); await expect(page.getByRole('button',{name:'Tema oscuro',exact:true})).toHaveAttribute('aria-pressed','true');
  await selectFlow(page);await page.getByRole('button',{name:'Simular',exact:true}).click();await expect(page.getByRole('button',{name:'Traspasar a Producción'})).toBeEnabled();
  await page.evaluate(()=>document.fonts.ready);await page.evaluate(()=>window.scrollTo(0,0));
  await page.screenshot({path:'../../theme-dark-desktop.png',fullPage:true});
  await page.getByRole('button',{name:'Tema claro',exact:true}).click();
  await expect(page.getByRole('button',{name:'Tema claro',exact:true})).toBeEnabled();
  await expect(page.locator('html')).toHaveAttribute('data-theme','light');expect(store.get(1)).toBe('light');
  await page.screenshot({path:'../../theme-light-desktop.png',fullPage:true});
})
test('cambiar de usuario no hereda el tema del anterior',async({page})=>{
  const store=new Map([[1,'dark']]);const user={...admin,id:1};
  await mockAPIs(page,{user,preferenceStore:store});await page.goto(appURL);
  await expect(page.getByRole('button',{name:'Tema oscuro',exact:true})).toHaveAttribute('aria-pressed','true');
  user.id=2;user.username='Otro usuario';await page.reload();
  await expect(page.getByRole('button',{name:'Tema claro',exact:true})).toHaveAttribute('aria-pressed','true');
  expect(store.get(1)).toBe('dark');
})
test('fallo al guardar revierte el tema y avisa',async({page})=>{
  await mockAPIs(page,{failPreferenceSave:true});await page.goto(appURL);
  await expect(page.getByRole('button',{name:'Tema oscuro',exact:true})).toBeEnabled();
  await page.getByRole('button',{name:'Tema oscuro',exact:true}).click();
  await expect(page.getByRole('status')).toContainText('No se pudo guardar el tema');
  await expect(page.locator('html')).toHaveAttribute('data-theme','light');
  await expect(page.getByRole('button',{name:'Tema claro',exact:true})).toHaveAttribute('aria-pressed','true');
})
test('selector de tema accesible en móvil y formularios oscuros',async({page})=>{
  const store=new Map([[1,'dark']]);await mockAPIs(page,{user:{...admin,id:1},preferenceStore:store});
  await page.setViewportSize({width:390,height:844});await page.goto(appURL);
  await expect(page.getByRole('button',{name:'Tema oscuro',exact:true})).toHaveAttribute('aria-pressed','true');
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
  await page.screenshot({path:'../../theme-dark-mobile.png',fullPage:true});
  await page.getByRole('button',{name:'Abrir navegación'}).click();
  await page.getByRole('button',{name:'Configuración',exact:true}).click();
  await expect(page.getByRole('heading',{name:'Configuración del sistema'})).toBeVisible();
  await expect(page.locator('html')).toHaveAttribute('data-theme','dark');
})

test('servidor anterior sin ruta de temas avisa una vez y bloquea nuevos intentos',async({page})=>{
  let requests=0;await mockAPIs(page);
  await page.route('**/api/preferences',async route=>{requests++;await route.fulfill({status:404,contentType:'text/html',body:'<!doctype html><h1>Not Found</h1>'})});
  await page.goto(appURL);await expect(page.getByRole('heading',{name:'Migración de flujos'})).toBeVisible();
  await expect(page.getByRole('button',{name:'Tema oscuro',exact:true})).toBeDisabled();
  await expect(page.getByRole('button',{name:'Tema claro',exact:true})).toBeDisabled();
  await page.getByRole('button',{name:/Actividad/}).click();
  await expect(page.locator('#console')).toContainText('instancia anterior');
  await expect(page.locator('#console')).not.toContainText('<!doctype');
  expect(requests).toBe(1);
})

<script setup>
import { computed, onMounted, ref } from 'vue'
import { BookOpen, ChevronLeft, ChevronRight, Database, GitBranch, LogOut, Menu, Moon, Sun, Settings, ShieldCheck, UserCog, Wifi, WifiOff, X } from '@lucide/vue'
import { api } from './api.js'
import MigrationPanel from './components/MigrationPanel.vue'
import PermissionsPanel from './components/PermissionsPanel.vue'
import ConsolePanel from './components/ConsolePanel.vue'
import AdminPanel from './components/AdminPanel.vue'
import ConfigPanel from './components/ConfigPanel.vue'

const active = ref(''); const sidebarOpen = ref(false); const collapsed = ref(false); const connected = ref(false); const booting = ref(true)
const user = ref({}); const flows = ref([]); const datasources = ref([]); const workbooks = ref([]); const projects = ref([]); const users = ref([]); const loading = ref({flow:false,ds:false,wb:false}); const entries = ref([])
const theme = ref(document.documentElement.dataset.theme === 'dark' ? 'dark' : 'light')
const themeUnavailable = ref(false); const themeLoading = ref(true); const themeSaving = ref(false); const themeStatus = ref('')
function applyTheme(value) {
  theme.value = value
  document.documentElement.dataset.theme = value
}
async function changeTheme(value) {
  if (themeLoading.value || themeSaving.value || themeUnavailable.value || theme.value === value) return
  const previous = theme.value
  themeSaving.value = true
  applyTheme(value)
  try {
    const result = await api('/api/preferences', { theme: value })
    if (!['light', 'dark'].includes(result.theme)) throw new Error('El servidor no confirmó la preferencia.')
    applyTheme(result.theme)
    themeStatus.value = `Tema ${result.theme === 'dark' ? 'oscuro' : 'claro'} guardado para tu usuario.`
  } catch (error) {
    applyTheme(previous)
    if (error.status === 404) themeUnavailable.value = true
    themeStatus.value = error.status === 404 ? 'Hay una versión anterior del migrador abierta y no guarda temas. Ciérrala y vuelve a abrir esta versión.' : 'No se pudo guardar el tema. Se mantuvo la preferencia anterior.'
    addLog({ message: `${themeStatus.value} ${error.message}`, type: 'error' })
  } finally { themeSaving.value = false }
}
const permissions = computed(() => user.value.perms || user.value.permissions || [])
const nav = computed(() => [
  {key:'flow',label:'Flujos',group:'Migraciones',icon:GitBranch,show:permissions.value.includes('migracion')},
  {key:'ds',label:'Fuentes de datos',group:'Migraciones',icon:Database,show:permissions.value.includes('fuentes')},
  {key:'wb',label:'Libros',group:'Migraciones',icon:BookOpen,show:permissions.value.includes('libros')},
  {key:'permissions',label:'Copiar permisos',group:'Permisos',icon:ShieldCheck,show:user.value.is_admin},
  {key:'admin',label:'Administrar usuarios',group:'Administración',icon:UserCog,show:user.value.is_admin},
  {key:'config',label:'Configuración',group:'Administración',icon:Settings,show:user.value.is_admin||user.value.config_only},
].filter(x=>x.show))
function addLog({message,type='info'}){entries.value.push({message,type,time:new Date().toLocaleTimeString('es-CL',{hour12:false})});if(entries.value.length>500)entries.value.splice(0,entries.value.length-500)}
function selectNav(item){
  active.value=item.key
  sidebarOpen.value=false
  if(item.key==='ds' && !datasources.value.length) loadKind('ds')
  if(item.key==='wb' && !workbooks.value.length) loadKind('wb')
  if(item.key==='flow' && !flows.value.length) loadKind('flow')
}
async function loadKind(kind, force=false){loading.value[kind]=true;try{if(kind==='flow'){const r=await api('/api/connect',{force}, {dedupe:!force});flows.value=r.flows||[];projects.value=r.projects||[];connected.value=true;addLog({message:`Conectado a Tableau: ${flows.value.length} ${flows.value.length===1?'flujo':'flujos'} en Test y ${projects.value.length} carpetas en Producción.`,type:'success'})}else{const r=await api(kind==='ds'?'/api/ds/list':'/api/wb/list',{force}, {dedupe:!force});if(kind==='ds')datasources.value=r.items||[];else workbooks.value=r.items||[];connected.value=true}}catch(e){addLog({message:e.message,type:'error'});if(kind==='flow')connected.value=false}finally{loading.value[kind]=false}}
async function refresh(kind){if(kind==='flow')await loadKind('flow',true);else await loadKind(kind,true)}
function afterConfigSaved(){
  if(user.value.config_only){addLog({message:'Configuración guardada. Cierra sesión e ingresa con tu cuenta corporativa para usar la app.',type:'success'});return}
  selectNav(nav.value[0]);refresh(nav.value[0]?.key || 'flow')
}
async function logout(){try{await api('/api/logout',{})}finally{location.href='/login'}}
// Señal de vida: en el modo navegador de respaldo la app se cierra sola cuando no hay pestañas abiertas.
setInterval(() => fetch('/healthz', { cache: 'no-store' }).catch(() => {}), 120000)

onMounted(async () => {
  try {
    const me = await api('/api/me', undefined, { dedupe: true })
    user.value = me.user || {}
    if (user.value.config_only) {
      // Usuario local «adm»: solo configuración, sin Tableau ni Oracle.
      themeLoading.value = false
      themeUnavailable.value = true
      active.value = 'config'
      addLog({ message: 'Sesión de configuración: completa Oracle y Tableau, guarda y luego ingresa con tu cuenta corporativa.', type: 'info' })
      return
    }
    try {
      const preferences = await api('/api/preferences')
      if (['light', 'dark'].includes(preferences.theme)) applyTheme(preferences.theme)
    } catch (error) { if (error.status === 404) themeUnavailable.value = true; addLog({message:`No se pudo cargar tu tema guardado: ${error.message}`,type:'warning'}) }
    finally { themeLoading.value = false }
    const jobs = []
    // /api/connect reinicia la sesión compartida de Test. Se ejecuta primero para que
    // no invalide una carga concurrente de libros o fuentes.
    if (permissions.value.includes('migracion')) await loadKind('flow')
    else {
      jobs.push(
        api('/api/projects', {}, { dedupe: true })
          .then(r => { projects.value = r.projects || [] })
          .catch(e => addLog({ message: `No se pudieron cargar las carpetas de Producción: ${e.message}`, type: 'warning' })),
      )
    }
    // Fuentes y libros se cargan bajo demanda al abrir su módulo. Esto reduce
    // drásticamente el tiempo inicial y evita tres paginaciones simultáneas.
    if (user.value.is_admin || permissions.value.length) {
      api('/api/dest_users', {}, { dedupe: true })
        .then(r => { users.value = r.users || [] })
        .catch(e => addLog({ message: `No se pudieron cargar los usuarios de Producción: ${e.message}`, type: 'warning' }))
    }
    await Promise.allSettled(jobs)
    const first = nav.value[0]
    if (first) {
      active.value = first.key
      if (first.key === 'ds') await loadKind('ds')
      if (first.key === 'wb') await loadKind('wb')
    }
  } catch (e) {
    addLog({ message: e.message, type: 'error' })
  } finally {
    booting.value = false
  }
})
</script>

<template><div class="app-shell" :class="{collapsed}"><aside class="app-sidebar" :class="{mobileOpen:sidebarOpen}"><div class="brand"><div class="brand-logo"><img :src="'/static/brand/pf-alimentos.png'" alt="PF Alimentos" width="200" height="75"></div><button class="mobile-close" @click="sidebarOpen=false" aria-label="Cerrar navegación"><X :size="20"/></button></div><div class="workspace-label"><span></span><div><strong>Migrador Tableau</strong><small>Gestión de contenido</small></div></div><nav class="main-nav" aria-label="Navegación principal"><template v-for="group in [...new Set(nav.map(x=>x.group))]" :key="group"><div class="nav-group">{{ group }}</div><button v-for="item in nav.filter(x=>x.group===group)" :key="item.key" :class="['nav-item',{active:active===item.key}]" @click="selectNav(item)" :title="collapsed?item.label:''"><component :is="item.icon" :size="19"/><span>{{ item.label }}</span></button></template></nav><div class="sidebar-signature"><span class="signature-dot"></span> Tecnología &amp; datos</div><button class="collapse-btn" @click="collapsed=!collapsed"><component :is="collapsed?ChevronRight:ChevronLeft" :size="17"/><span>Contraer</span></button></aside><div v-if="sidebarOpen" class="sidebar-backdrop" @click="sidebarOpen=false"></div><div class="app-main"><header class="topbar"><button class="mobile-menu" @click="sidebarOpen=true" aria-label="Abrir navegación"><Menu :size="21"/></button><img class="mobile-pf-logo" :src="'/static/brand/pf-alimentos.png'" alt="PF Alimentos" width="200" height="75"><div class="environment"><span class="environment-label">Ambiente</span><span class="env-badge test">TEST</span><ChevronRight :size="14"/><span class="env-badge prod">PRODUCCIÓN</span></div><div class="topbar-right"><div class="theme-switch" role="group" aria-label="Tema de la interfaz"><button type="button" :aria-pressed="theme==='light'" :disabled="themeLoading || themeSaving || themeUnavailable" @click="changeTheme('light')" title="Tema claro" aria-label="Tema claro"><Sun :size="15"/><span>Claro</span></button><button type="button" :aria-pressed="theme==='dark'" :disabled="themeLoading || themeSaving || themeUnavailable" @click="changeTheme('dark')" title="Tema oscuro" aria-label="Tema oscuro"><Moon :size="15"/><span>Oscuro</span></button></div><span class="sr-only" role="status">{{ themeStatus }}</span><span :class="['connection-pill',{online:connected}]"><component :is="connected?Wifi:WifiOff" :size="15"/>{{ connected?'Conectado':'Sin conexión' }}</span><div class="user-pill"><div class="avatar">{{ (user.username||user.email||'U').slice(0,2).toUpperCase() }}</div><div><strong>{{ user.username || user.email || 'Usuario' }}</strong><span>{{ user.config_only?'Configuración':user.is_admin?'Administrador':'Usuario' }}</span></div></div><button class="icon-btn" title="Cerrar sesión" @click="logout"><LogOut :size="18"/></button></div></header><main class="content-area"><div v-if="booting" class="boot-screen"><span class="spinner large"></span><strong>Conectando con Tableau…</strong><p>Cargando flujos, carpetas y usuarios.</p></div><MigrationPanel v-else-if="active==='flow'" :key="active" kind="flow" :items="flows" :projects="projects" :users="users" :loading="loading.flow" @log="addLog" @refresh="refresh"/><MigrationPanel v-else-if="active==='ds'" :key="active" kind="ds" :items="datasources" :projects="projects" :users="users" :loading="loading.ds" @log="addLog" @refresh="refresh"/><MigrationPanel v-else-if="active==='wb'" :key="active" kind="wb" :items="workbooks" :projects="projects" :users="users" :loading="loading.wb" @log="addLog" @refresh="refresh"/><PermissionsPanel v-else-if="active==='permissions'" :key="active" @log="addLog"/><AdminPanel v-else-if="active==='admin'" :key="active" @log="addLog"/><ConfigPanel v-else-if="active==='config'" :key="active" @log="addLog" @saved="afterConfigSaved"/><div v-else class="panel"><h1>Sin módulos autorizados</h1><p>Pide al administrador de la aplicación que te dé acceso a algún módulo.</p></div></main><ConsolePanel :entries="entries" @clear="entries=[]"/></div></div></template>

<script setup>
import { computed, ref, watch } from 'vue'
import { AlertTriangle, ArrowRight, CheckCircle2, Database, FileText, GitBranch, RefreshCw, Rocket, ShieldCheck } from '@lucide/vue'
import AppSelect from './AppSelect.vue'
import { api } from '../api.js'

const props = defineProps({ kind: { type: String, required: true }, items: { type: Array, default: () => [] }, projects: { type: Array, default: () => [] }, users: { type: Array, default: () => [] }, loading: Boolean })
const emit = defineEmits(['log', 'refresh'])
const lastBackup = ref(null)
const selected = ref(''); const project = ref(''); const outputProject = ref(''); const viewers = ref([]); const note = ref('')
const snapshot = ref(null); const deps = ref([]); const allDs = ref([]); const rebind = ref({}); const busy = ref(false); const preview = ref(null)
const inspecting = ref(false); const inspectionOk = ref(false); let selectionGeneration = 0
const excelConnections = ref([]); const excelPaths = ref({}); const flowDs = ref([]); const flowDsAll = ref([]); const flowDsPick = ref({})
const title = computed(() => ({ flow:'Migración de flujos', ds:'Migración de fuentes de datos', wb:'Migración de libros' })[props.kind])
const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`
const hasConnections = computed(() => (props.kind === 'flow' && (excelConnections.value.length || flowDs.value.length)) || (props.kind === 'wb' && deps.value.length))
const permissionStep = computed(() => hasConnections.value ? 4 : 3)
const depStatus = { ok:'Encontrada en Producción', other_project:'Está en otra carpeta: confírmala', ambiguous:'Hay varias con ese nombre: elige la correcta', missing:'No está en Producción: elige su equivalente' }
const icon = computed(() => ({ flow:GitBranch, ds:Database, wb:FileText })[props.kind])
const options = computed(() => props.items.map(x => typeof x === 'string' ? ({ value:x, label:x }) : ({ value:String(x.id), label:x.name, subtitle:x.project_name || '' })))
const projectOptions = computed(() => props.projects.map(x => ({ value:x, label:x })))
const userOptions = computed(() => props.users.map(x => ({ value:String(x.id), label:x.fullname || x.name, subtitle:x.name })))
const selectedName = computed(() => options.value.find(x => x.value === selected.value)?.label || '')
const ready = computed(() => inspectionOk.value && !inspecting.value && selected.value && project.value && (props.kind !== 'flow' || outputProject.value))
const capabilityEs = {Read:'Ver',Write:'Editar',ExportData:'Descargar datos',ExportImage:'Descargar imagen',Filter:'Filtrar',AddComment:'Comentar',ViewComments:'Ver comentarios',ShareView:'Compartir',Download:'Descargar',WebAuthoring:'Edición web',ChangePermissions:'Cambiar permisos',Delete:'Eliminar',Save:'Guardar'}
const permissionRows = computed(() => (snapshot.value?.permissions || []).map(row => ({
  ...row,
  grantee: row.granteeName || (row.granteeType === 'group' ? 'Grupo no disponible' : 'Usuario no disponible'),
  typeLabel: row.granteeType === 'group' ? 'Grupo' : 'Usuario',
  capabilityLabel: capabilityEs[row.capability] || row.capability,
  modeLabel: row.mode === 'Allow' ? 'Permitir' : 'Denegar',
})))
const finalDescription = computed(() => {
  const old = snapshot.value?.description?.trim() || ''
  const fresh = note.value.trim() ? `[fecha y hora] tu usuario: ${note.value.trim()}` : ''
  return [old, fresh].filter(Boolean).join('\n') || 'Sin descripción'
})
function syncSnapshotViewers() {
  // Las reglas actuales se conservan en el backend; este selector añade accesos nuevos.
}

function log(message, type='info') { emit('log', { message, type }) }
async function loadSnapshot() {
  const generation = ++selectionGeneration
  inspectionOk.value = false
  snapshot.value = null; deps.value = []; preview.value = null
  rebind.value = {}; excelConnections.value = []; excelPaths.value = {}; flowDs.value = []; flowDsPick.value = {}; viewers.value = []
  if (!selected.value) { inspecting.value = false; return }
  inspecting.value = true
  try {
    const id = selected.value
    const [state, wb, flowExcel, flowRefs] = await Promise.all([
      api('/api/content_permissions', { kind: props.kind, id, dest_project: project.value }, { dedupe:true }),
      props.kind === 'wb' ? api('/api/wb/deps', { id }, { dedupe:true }) : Promise.resolve(null),
      props.kind === 'flow' ? api('/api/detect_excel', { flow:id }, { dedupe:true }) : Promise.resolve(null),
      props.kind === 'flow' ? api('/api/check_datasources', { flow:id }, { dedupe:true }) : Promise.resolve(null),
    ])
    if (generation !== selectionGeneration) return
    snapshot.value = state
    syncSnapshotViewers()
    if (wb) {
      deps.value = wb.deps || []; allDs.value = wb.all_datasources || []
      for (const d of deps.value) if (d.suggestion?.content_url) rebind.value[d.repo_id] = d.suggestion.content_url
    }
    if (flowExcel) {
      excelConnections.value = flowExcel.excel_connections || []
      for (const x of excelConnections.value) {
        const name = x.suggested_name || x.filename || ''
        excelPaths.value[x.idx] = ''
      }
    }
    if (flowRefs) {
      flowDs.value = flowRefs.refs || []; flowDsAll.value = flowRefs.all_datasources || []
      for (const d of flowDs.value) if (d.suggestion?.content_url) flowDsPick.value[`${d.datasourceName}|${d.projectName}`] = d.suggestion.content_url
    }
    log(`“${selectedName.value}” revisado: ${plural(state.permissions?.length || 0, 'regla de permiso', 'reglas de permiso')} en Producción.`, 'success')
    inspectionOk.value = true
  } catch (e) { if (generation === selectionGeneration) log(`No se pudo revisar “${selectedName.value}”: ${e.message}`, 'error') }
  finally { if (generation === selectionGeneration) inspecting.value = false }
}
watch([selected, project], loadSnapshot)
watch(() => JSON.stringify(payload(true)), () => { preview.value = null })
watch(() => props.users, syncSnapshotViewers)
function reset() { selected.value=''; project.value=''; outputProject.value=''; viewers.value=[]; note.value=''; snapshot.value=null; deps.value=[]; preview.value=null; rebind.value={}; excelConnections.value=[]; excelPaths.value={}; flowDs.value=[]; flowDsAll.value=[]; flowDsPick.value={} }
function splitCloudPath(value) { const parts=String(value||'').replace(/\\/g,'/').split('/').filter(Boolean); const name=parts.pop()||''; return name.includes('.') ? {folder:parts.join('/'),name} : null }
function payload(dry) {
  const base = { dry_run:dry, viewers:viewers.value, note:note.value }
  if (props.kind === 'flow') return {
    ...base, flow:selected.value, dest_project:project.value, output_project:outputProject.value,
    excel_replacements:excelConnections.value.map(x=>({x,p:splitCloudPath(excelPaths.value[x.idx])})).filter(x=>x.p).map(({x,p})=>({idx:x.idx,action:'replace',cloud_path:p.folder,cloud_name:p.name,new_filename:p.name})),
    ds_rebind:flowDs.value.map(d=>{const cu=flowDsPick.value[`${d.datasourceName}|${d.projectName}`];const to=flowDsAll.value.find(x=>x.content_url===cu);return to?{from_name:d.datasourceName,from_project:d.projectName,to_name:to.name,to_project:to.project,to_content_url:cu}:null}).filter(Boolean),
  }
  const p = { ...base, id:selected.value, dest_project:project.value }
  if (props.kind === 'wb') {
    p.wb_rebind = deps.value.map(d => ({
      from_caption:d.caption,
      from_repo_id:d.repo_id,
      to_content_url:rebind.value[d.repo_id] || '',
      to_name:(allDs.value.find(x => x.content_url === rebind.value[d.repo_id]) || {}).name || '',
    })).filter(x => x.to_content_url)
  }
  return p
}
async function run(dry) {
  if (!ready.value || busy.value) return
  if (!dry && !preview.value) { log('Primero simula la publicación.', 'warning'); return }
  if (!dry && !confirm(`¿Publicar “${selectedName.value}” en PRODUCCIÓN?\n\nSi ya existe, se reemplazará. Antes se guarda un respaldo de la versión actual.`)) return
  if (dry) preview.value = null
  busy.value = true
  try {
    const path = props.kind === 'flow' ? '/api/migrate' : props.kind === 'ds' ? '/api/ds/migrate' : '/api/wb/migrate'
    const result = await api(path, { ...payload(dry), ...(dry ? {} : { simulation_token: preview.value.simulation_token }) }, { timeout: 600000 })
    ;(result.logs || []).forEach(x => log(x.msg, x.type === 'success' ? 'success' : x.type || 'info'))
    if (dry) { preview.value = result; log(`Simulación correcta de “${selectedName.value}”. Ya puedes publicar.`, 'success') }
    else { lastBackup.value = window.pywebview?.api?.open_path ? result.backup_path : null; log(`“${result.name || result.flow || selectedName.value}” ${result.state === 'COMPLETED_WITH_WARNINGS' ? 'se publicó con advertencias: revísalas arriba.' : 'se publicó correctamente en Producción.'}`, result.state === 'COMPLETED_WITH_WARNINGS' ? 'warning' : 'success'); reset(); emit('refresh', props.kind) }
  } catch (e) { log(e.message, 'error') }
  finally { busy.value = false }
}
async function revealBackup() {
  try {
    if (!(await window.pywebview.api.open_path(lastBackup.value))) {
      log('No se encontró el respaldo local.', 'warning')
    }
  } catch { log('No se pudo abrir la carpeta del respaldo.', 'warning') }
}
</script>

<template>
  <section class="module-page">
    <button v-if="lastBackup" class="secondary-btn" @click="revealBackup">Abrir respaldo de la última publicación</button>
    <header class="page-heading"><div class="heading-icon"><component :is="icon" :size="22"/></div><div><span class="eyebrow">Test <ArrowRight :size="12"/> Producción</span><h1>{{ title }}</h1><p>Elige qué publicar, revisa sus conexiones y permisos, simula y publica en Producción.</p></div><button class="secondary-btn refresh" @click="$emit('refresh', kind)"><RefreshCw :size="16"/> Actualizar</button></header>
    <div class="workflow-rail" aria-label="Etapas de publicación">
      <div :class="{complete:!!selected}"><span>01</span><p><strong>Elige el contenido</strong><small>Qué publicar y en qué carpeta</small></p><CheckCircle2 v-if="selected" :size="17"/></div>
      <ArrowRight :size="16" class="workflow-arrow"/>
      <div :class="{complete:!!ready}"><span>02</span><p><strong>Revisa conexiones y permisos</strong><small>Lo que ya existe se conserva</small></p><CheckCircle2 v-if="ready" :size="17"/></div>
      <ArrowRight :size="16" class="workflow-arrow"/>
      <div :class="{complete:!!preview}"><span>03</span><p><strong>Simula y publica</strong><small>Confirma el paso a Producción</small></p><CheckCircle2 v-if="preview" :size="17"/></div>
    </div>
    <fieldset class="step-grid" :disabled="busy" style="border:0;padding:0;margin:0;min-width:0">
      <article class="panel step-card"><div class="step-head"><span>1</span><div><h2>Contenido en Test</h2><p>Busca por nombre o carpeta.</p></div><CheckCircle2 v-if="selected" class="step-ok" :size="20"/></div><AppSelect v-model="selected" :options="options" :loading="loading" :placeholder="`Seleccionar ${kind === 'flow' ? 'flujo' : kind === 'ds' ? 'fuente' : 'libro'}…`" /></article>
      <article class="panel step-card"><div class="step-head"><span>2</span><div><h2>Destino en Producción</h2><p>Carpeta donde quedará publicado.</p></div><CheckCircle2 v-if="project && (kind !== 'flow' || outputProject)" class="step-ok" :size="20"/></div><div class="form-grid"><label><span>{{ kind === 'flow' ? 'Carpeta del flujo' : 'Carpeta de destino' }}</span><AppSelect v-model="project" :options="projectOptions" placeholder="Elegir carpeta…"/></label><label v-if="kind === 'flow'"><span>Carpeta de las salidas del flujo</span><AppSelect v-model="outputProject" :options="projectOptions" placeholder="Elegir carpeta…"/></label></div></article>
      <article v-if="kind==='flow' && (excelConnections.length || flowDs.length)" class="panel step-card full"><div class="step-head"><span>3</span><div><h2>Conexiones del flujo</h2><p>A qué quedará conectado el flujo en Producción.</p></div></div><div class="flow-connections"><div v-if="excelConnections.length"><h3>Archivos Excel · {{ excelConnections.length }}</h3><p class="field-help">Para reemplazar un archivo, escribe su ruta en la nube (Carpeta/Archivo.xlsx). Si lo dejas vacío, se mantiene la conexión actual.</p><label v-for="x in excelConnections" :key="x.idx" class="connection-row"><span><strong>{{ x.nodeName || x.suggested_name || `Excel ${x.idx+1}` }}</strong><small>{{ (x.sheets||[]).join(', ') || 'Sin hojas detectadas' }}</small></span><input v-model="excelPaths[x.idx]" placeholder="Carpeta/Archivo.xlsx"></label></div><div v-if="flowDs.length"><h3>Fuentes publicadas · {{ flowDs.length }}</h3><div v-for="d in flowDs" :key="`${d.datasourceName}-${d.projectName}`" class="connection-row"><span><strong>{{ d.datasourceName }}</strong><small>{{ depStatus[d.status] || d.status }}</small></span><AppSelect v-if="d.status!=='ok'" v-model="flowDsPick[`${d.datasourceName}|${d.projectName}`]" :options="flowDsAll.map(x=>({value:x.content_url,label:x.name,subtitle:x.project}))" placeholder="Elegir fuente de Producción…"/><span v-else class="status-badge success">Enlazada</span></div></div></div></article>
      <article v-if="kind === 'wb' && deps.length" class="panel step-card full"><div class="step-head"><span>3</span><div><h2>Fuentes de datos del libro</h2><p>Elige la fuente de Producción a la que quedará conectado.</p></div></div><div class="dependency-list"><div v-for="d in deps" :key="d.repo_id" class="dependency-row"><div><strong>{{ d.caption }}</strong><small :class="`status-${d.status}`">{{ depStatus[d.status] || d.status }}</small></div><AppSelect v-model="rebind[d.repo_id]" :options="allDs.map(x => ({value:x.content_url,label:x.name,subtitle:x.project}))" placeholder="Seleccionar fuente en Producción…"/></div></div></article>
      <article class="panel step-card full"><div class="step-head"><span>{{ permissionStep }}</span><div><h2>Permisos y descripción</h2><p>Lo que ya existe en Producción se conserva al reemplazar.</p></div><ShieldCheck :size="20" class="step-neutral"/></div><div v-if="inspecting" class="loading-row"><span class="spinner"></span> Consultando Producción…</div><p v-else-if="selected && !inspectionOk" role="alert">No se pudo validar el contenido. Revisa el panel Actividad y vuelve a seleccionarlo.</p><div v-else-if="snapshot" class="metadata-grid"><div><label class="field-label">Dar acceso de visualización a</label><AppSelect v-model="viewers" multiple :options="userOptions" placeholder="Seleccionar usuarios…"/><p class="field-help">Solo agrega accesos: los permisos que ya existen se conservan y no se quita ninguno.</p><div class="permission-list"><span v-for="v in snapshot.viewers || []" :key="`${v.name}-${v.via}`" class="permission-chip">{{ v.name }} <small>{{ v.via }}</small></span><span v-if="!snapshot.viewers?.length" class="empty-inline">Sin permisos directos: el acceso puede venir de la carpeta.</span></div></div><div><label class="field-label">Nota de este paso a Producción</label><textarea v-model="note" maxlength="3500" rows="4" placeholder="Motivo del cambio…"></textarea><p class="field-help">Se agrega al final de la descripción con la fecha, la hora y tu usuario.</p></div><div class="description-preview"><strong>Descripción actual</strong><pre>{{ snapshot.description || 'Sin descripción.' }}</pre></div><div class="description-preview"><strong>Así quedará la descripción</strong><pre>{{ finalDescription }}</pre></div><details class="permission-details"><summary>Ver {{ plural(permissionRows.length, 'regla de permiso actual', 'reglas de permiso actuales') }}</summary><div class="table-wrap"><table><thead><tr><th>Usuario o grupo</th><th>Tipo</th><th>Permiso</th><th>Estado</th></tr></thead><tbody><tr v-for="(row,index) in permissionRows" :key="index"><td>{{ row.grantee }}</td><td><span class="type-badge">{{ row.typeLabel }}</span></td><td>{{ row.capabilityLabel }}</td><td><span :class="['status-badge',row.modeLabel==='Permitir'?'success':'danger']">{{ row.modeLabel }}</span></td></tr></tbody></table></div><div v-if="!permissionRows.length" class="large-empty">No hay reglas directas: el acceso puede venir de la carpeta.</div></details></div></article>
      <article class="panel publish-card full"><div><span class="eyebrow">Confirmación</span><h2>Resumen</h2><ul><li><span>Contenido</span><strong>{{ selectedName || 'Pendiente' }}</strong></li><li><span>Destino</span><strong>{{ project || 'Pendiente' }}</strong></li><li><span>Accesos nuevos</span><strong>{{ viewers.length ? plural(viewers.length, 'usuario', 'usuarios') : 'Ninguno' }}</strong></li><li><span>Validación</span><strong :class="ready ? 'text-success' : 'text-warning'">{{ preview ? 'Simulación aprobada' : ready ? 'Lista para simular' : 'Completa los pasos anteriores' }}</strong></li></ul></div><div class="publish-actions"><button class="secondary-btn" :disabled="!ready || busy" @click="run(true)"><RefreshCw :size="17"/> {{ busy ? 'Procesando…' : 'Simular' }}</button><button class="danger-btn" :disabled="!ready || !preview || busy" @click="run(false)"><Rocket :size="17"/> Publicar en Producción</button><p v-if="!preview"><AlertTriangle :size="14"/> Simula primero: se revisa todo sin tocar Producción.</p></div></article>
    </fieldset>
  </section>
</template>

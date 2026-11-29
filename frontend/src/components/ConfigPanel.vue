<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { AlertTriangle, FolderOpen, RefreshCw, Save, Settings } from '@lucide/vue'
import { api } from '../api.js'

const emit = defineEmits(['log', 'saved'])
const schema = ref([])
const values = ref({})
const original = ref({})
const configured = ref({})
const native = ref(window.pywebview?.api)
const loading = ref(false)
const saving = ref(false)
const path = ref('')
const dirty = computed(() => JSON.stringify(values.value) !== JSON.stringify(original.value))

function log(message, type = 'info') { emit('log', { message, type }) }
async function load() {
  loading.value = true
  try {
    const result = await api('/api/admin/env')
    schema.value = result.schema || []
    values.value = { ...(result.values || {}) }
    original.value = { ...values.value }
    configured.value = result.configured || {}
    path.value = result.path || ''
  } catch (error) { log(error.message, 'error') }
  finally { loading.value = false }
}
function detectBridge() { native.value = window.pywebview?.api }
async function pickFolder(key) {
  try {
    const folder = await native.value.pick_folder()
    if (folder) values.value[key] = folder
  } catch { log('No se pudo seleccionar la carpeta.', 'error') }
}
async function save() {
  if (!dirty.value || saving.value) return
  if (!confirm('¿Guardar la configuración? Se reiniciarán las conexiones con Tableau y Oracle.')) return
  saving.value = true
  try {
    const changed = Object.fromEntries(Object.entries(values.value).filter(([k,v]) => original.value[k] !== v))
    const result = await api('/api/admin/env/save', { vars: changed })
    await load()
    log(`Configuración guardada (${result.count} campo(s)). Las conexiones se renuevan solas.`, 'success')
    emit('saved')
  } catch (error) { log(error.message, 'error') }
  finally { saving.value = false }
}
onMounted(() => {
  window.addEventListener('pywebviewready', detectBridge)
  detectBridge()
  load()
})
onUnmounted(() => window.removeEventListener('pywebviewready', detectBridge))
</script>

<template>
  <section class="module-page">
    <header class="page-heading"><div class="heading-icon"><Settings :size="22"/></div><div><span class="eyebrow">Solo administradores</span><h1>Configuración del sistema</h1><p>Conexión con Tableau, Oracle y Microsoft.</p></div><button class="secondary-btn refresh" :disabled="loading" @click="load"><RefreshCw :size="16"/> Recargar</button></header>
    <div class="config-warning"><AlertTriangle :size="18"/><div><strong>Información confidencial</strong><p>Las claves y los PAT se guardan en el almacén seguro del sistema y nunca se muestran. Para cambiar uno, escribe el valor nuevo.</p></div></div>
    <div v-if="loading" class="panel loading-row admin-loading"><span class="spinner"></span> Cargando configuración…</div>
    <div v-else class="config-grid">
      <article v-for="group in schema" :key="group.group" class="panel config-card"><header><h2>{{ group.group }}</h2><span>{{ group.fields.length }} campos</span></header><div class="config-fields"><label v-for="field in group.fields" :key="field[0]"><span>{{ field[1] }}</span><div class="secret-input">
          <input v-model="values[field[0]]" :type="field[2] ? 'password' : 'text'"
                 :autocomplete="field[2] ? 'new-password' : 'off'"
                 :placeholder="field[2] ? (configured[field[0]] ? 'Escribe para reemplazar' : 'Sin configurar') : ''">
          <button v-if="field[0] === 'TNS_ADMIN' && native?.pick_folder" type="button"
                  title="Elegir carpeta" @click="pickFolder(field[0])"><FolderOpen :size="16"/></button>
        </div>
        <small v-if="field[2]">{{ configured[field[0]] ? 'Guardado en el almacén seguro' : 'Falta configurar' }}</small>
        <small v-else>{{ field[0] }}</small></label></div></article>
    </div>
    <footer class="config-footer"><div><strong>{{ dirty ? 'Hay cambios sin guardar' : 'Sin cambios pendientes' }}</strong><span>{{ path }}</span></div><button class="primary-btn" :disabled="!dirty || saving" @click="save"><span v-if="saving" class="spinner light"></span><Save v-else :size="16"/> Guardar configuración</button></footer>
  </section>
</template>

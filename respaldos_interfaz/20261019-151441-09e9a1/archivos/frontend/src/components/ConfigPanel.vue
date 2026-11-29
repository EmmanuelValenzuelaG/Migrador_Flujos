<script setup>
import { computed, onMounted, ref } from 'vue'
import { AlertTriangle, Eye, EyeOff, RefreshCw, Save, Settings } from '@lucide/vue'
import { api } from '../api.js'

const emit = defineEmits(['log', 'saved'])
const schema = ref([])
const values = ref({})
const original = ref({})
const visible = ref(new Set())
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
    path.value = result.path || ''
  } catch (error) { log(error.message, 'error') }
  finally { loading.value = false }
}
function toggleSecret(key) { const next = new Set(visible.value); next.has(key) ? next.delete(key) : next.add(key); visible.value = next }
async function save() {
  if (!dirty.value || saving.value) return
  if (!confirm('¿Guardar la configuración y reiniciar las conexiones de Tableau y Oracle?')) return
  saving.value = true
  try {
    const changed = Object.fromEntries(Object.entries(values.value).filter(([k,v]) => original.value[k] !== v))
    const result = await api('/api/admin/env/save', { vars: changed })
    original.value = { ...values.value }
    log(`Configuración actualizada: ${result.count} variable(s). Las conexiones se renovarán automáticamente.`, 'success')
    emit('saved')
  } catch (error) { log(error.message, 'error') }
  finally { saving.value = false }
}
onMounted(load)
</script>

<template>
  <section class="module-page">
    <header class="page-heading"><div class="heading-icon"><Settings :size="22"/></div><div><span class="eyebrow">Solo administradores</span><h1>Configuración del sistema</h1><p>Credenciales y parámetros de los servicios internos.</p></div><button class="secondary-btn refresh" :disabled="loading" @click="load"><RefreshCw :size="16"/> Recargar</button></header>
    <div class="config-warning"><AlertTriangle :size="18"/><div><strong>Información confidencial</strong><p>Los secretos nunca se envían al frontend de usuarios sin rol administrador ni se escriben en logs.</p></div></div>
    <div v-if="loading" class="panel loading-row admin-loading"><span class="spinner"></span> Cargando configuración…</div>
    <div v-else class="config-grid">
      <article v-for="group in schema" :key="group.group" class="panel config-card"><header><h2>{{ group.group }}</h2><span>{{ group.fields.length }} variables</span></header><div class="config-fields"><label v-for="field in group.fields" :key="field[0]"><span>{{ field[1] }}</span><div class="secret-input"><input v-model="values[field[0]]" :type="field[2] && !visible.has(field[0]) ? 'password' : 'text'" :autocomplete="field[2] ? 'new-password' : 'off'"><button v-if="field[2]" type="button" :title="visible.has(field[0]) ? 'Ocultar' : 'Mostrar'" @click="toggleSecret(field[0])"><component :is="visible.has(field[0]) ? EyeOff : Eye" :size="16"/></button></div><small>{{ field[0] }}</small></label></div></article>
    </div>
    <footer class="config-footer"><div><strong>{{ dirty ? 'Hay cambios sin guardar' : 'Configuración sincronizada' }}</strong><span>{{ path }}</span></div><button class="primary-btn" :disabled="!dirty || saving" @click="save"><span v-if="saving" class="spinner light"></span><Save v-else :size="16"/> Guardar configuración</button></footer>
  </section>
</template>

<script setup>
import { computed, onMounted, onBeforeUnmount, ref } from 'vue'
import { RefreshCw, Save, Search, Shield, UserCog } from '@lucide/vue'
import { api } from '../api.js'

const emit = defineEmits(['log'])
const query = ref('')
const users = ref([])
const modules = ref([])
const loading = ref(false)
const saving = ref(new Set())
let searchTimer; let generation = 0

function log(message, type = 'info') { emit('log', { message, type }) }
async function load() {
  const current = ++generation
  loading.value = true
  try {
    const result = await api('/api/admin/users', { q: query.value.trim() })
    if (current !== generation) return
    users.value = result.users || []
    modules.value = result.modules || []
    log(`${users.value.length} usuarios cargados desde Oracle.`, 'success')
  } catch (error) { log(error.message, 'error') }
  finally { if(current === generation) loading.value = false }
}
function search() { clearTimeout(searchTimer); searchTimer = setTimeout(load, 350) }
function toggleModule(user, key) {
  const set = new Set(user.modules || [])
  set.has(key) ? set.delete(key) : set.add(key)
  user.modules = [...set]
}
async function save(user) {
  if (saving.value.has(user.id)) return
  saving.value = new Set([...saving.value, user.id])
  try {
    const result = await api('/api/admin/user/roles', { user_id: user.id, modules: user.modules || [], admin: !!user.is_admin })
    log(result.changed ? `Accesos de ${user.name || user.email} guardados (${result.changed} cambio(s)).` : `${user.name || user.email} no tenía cambios por guardar.`, 'success')
  } catch (error) { log(`No se pudieron guardar los accesos de ${user.name || user.email}: ${error.message}`, 'error') }
  finally { const next = new Set(saving.value); next.delete(user.id); saving.value = next }
}
onMounted(load)
onBeforeUnmount(() => { clearTimeout(searchTimer); generation++ })
</script>

<template>
  <section class="module-page">
    <header class="page-heading"><div class="heading-icon"><UserCog :size="22"/></div><div><span class="eyebrow">Administración Oracle</span><h1>Usuarios y accesos</h1><p>Elige a qué módulos entra cada persona. Los demás roles de Oracle no se modifican.</p></div><button class="secondary-btn refresh" :disabled="loading" @click="load"><RefreshCw :size="16"/> Actualizar</button></header>
    <article class="panel admin-panel">
      <div class="admin-toolbar"><div class="search-box"><Search :size="17"/><input v-model="query" placeholder="Buscar por nombre o correo…" @input="search"></div><span class="result-count">{{ users.length }} usuario(s)</span></div>
      <div v-if="loading" class="loading-row admin-loading"><span class="spinner"></span> Consultando usuarios y roles…</div>
      <div v-else class="user-grid">
        <article v-for="user in users" :key="user.id" class="user-card">
          <header><div class="avatar">{{ (user.name || user.email || 'U').slice(0,2).toUpperCase() }}</div><div><strong>{{ user.name || 'Sin nombre' }}</strong><span>{{ user.email }}</span></div><span :class="['status-badge', user.active ? 'success' : 'neutral']">{{ user.active ? 'Activo' : 'Inactivo' }}</span></header>
          <div class="role-list"><label class="role-option admin-role"><input v-model="user.is_admin" type="checkbox"><span><Shield :size="15"/><strong>Administración total</strong><small>Todos los módulos, usuarios y configuración.</small></span></label><label v-for="mod in modules" :key="mod.key" class="role-option"><input type="checkbox" :checked="(user.modules || []).includes(mod.key)" @change="toggleModule(user, mod.key)"><span><strong>{{ mod.label }}</strong></span></label></div>
          <button class="primary-btn save-user" :disabled="saving.has(user.id) || !user.active" @click="save(user)"><span v-if="saving.has(user.id)" class="spinner light"></span><Save v-else :size="15"/> Guardar accesos</button>
        </article>
        <div v-if="!users.length" class="large-empty">No se encontraron usuarios con ese criterio.</div>
      </div>
    </article>
  </section>
</template>

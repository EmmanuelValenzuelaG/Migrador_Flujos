<script setup>
import { downloadText } from '../native.js'
import { computed, nextTick, ref, watch } from 'vue'
import { ChevronDown, ChevronUp, Copy, Download, Trash2 } from '@lucide/vue'
const props = defineProps({ entries: { type: Array, default: () => [] } })
const emit = defineEmits(['clear'])
const open = ref(false)
const downloadError = ref('')
const filter = ref('all')
const autoScroll = ref(true)
const body = ref(null)
const filtered = computed(() => filter.value === 'all' ? props.entries : props.entries.filter(x => x.type === filter.value))
async function copy() { await navigator.clipboard.writeText(props.entries.map(x => `[${x.time}] ${x.message}`).join('\n')) }
async function download() {
  downloadError.value = ''
  const text = props.entries.map(entry =>
    `[${entry.time}] [${entry.type.toUpperCase()}] ${entry.message}`).join('\n')
  try { await downloadText('bitacora-migrador.txt', text, 'text/plain;charset=utf-8') }
  catch { downloadError.value = 'No se pudo guardar la bitácora.' }
}
watch(() => props.entries.length, async () => { if (!autoScroll.value) return; await nextTick(); if (body.value) body.value.scrollTop = body.value.scrollHeight })
</script>
<template>
  <aside class="console-panel" :class="{expanded:open}">
    <header>
      <button class="console-title" :aria-expanded="open" aria-controls="console-content" @click="open = !open"><component :is="open ? ChevronDown : ChevronUp" :size="17"/> Actividad <span>{{ entries.length }}</span></button>
      <div><button class="icon-btn" title="Copiar" @click="copy"><Copy :size="16"/></button><button class="icon-btn" title="Descargar" @click="download"><Download :size="16"/></button><button class="icon-btn" title="Limpiar" @click="$emit('clear')"><Trash2 :size="16"/></button></div>
    </header>
    <p v-if="downloadError" role="alert">{{ downloadError }}</p>
    <div id="console-content" v-if="open">
      <nav class="log-filters"><button v-for="f in ['all','info','success','warning','error']" :key="f" :class="{ active: filter === f }" @click="filter = f">{{ {all:'Todos',info:'Información',success:'Éxito',warning:'Advertencias',error:'Errores'}[f] }}</button><label class="auto-scroll"><input v-model="autoScroll" type="checkbox"> Seguir actividad</label></nav>
      <div id="console" ref="body" class="console-body" aria-live="polite">
        <div v-if="!filtered.length" class="console-empty">Aún no hay actividad.</div>
        <div v-for="(entry, i) in filtered" :key="i" :class="['log-line', entry.type]"><time>{{ entry.time }}</time><span>{{ entry.message }}</span></div>
      </div>
    </div>
  </aside>
</template>

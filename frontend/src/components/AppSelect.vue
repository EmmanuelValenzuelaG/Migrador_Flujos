<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { Check, ChevronDown, Search, X } from '@lucide/vue'

const props = defineProps({
  modelValue: { type: [String, Array], default: '' },
  options: { type: Array, default: () => [] },
  multiple: Boolean,
  loading: Boolean,
  disabled: Boolean,
  placeholder: { type: String, default: 'Seleccionar…' },
  emptyText: { type: String, default: 'Sin resultados' },
})
const emit = defineEmits(['update:modelValue', 'change'])
const root = ref(null)
const open = ref(false)
const query = ref('')
const selectedIds = computed(() => props.multiple ? (Array.isArray(props.modelValue) ? props.modelValue : []) : [props.modelValue].filter(Boolean))
const byId = computed(() => new Map(props.options.map(x => [String(x.value ?? x.id), x])))
const filtered = computed(() => {
  const q = query.value.trim().toLocaleLowerCase('es')
  if (!q) return props.options.slice(0, 300)
  return props.options.filter(x => `${x.label || x.name} ${x.subtitle || x.email || ''}`.toLocaleLowerCase('es').includes(q)).slice(0, 300)
})
function labelOf(id) { const x = byId.value.get(String(id)); return x?.label || x?.name || id }
function choose(id) {
  id = String(id)
  if (props.multiple) {
    const next = selectedIds.value.includes(id) ? selectedIds.value.filter(x => x !== id) : [...selectedIds.value, id]
    emit('update:modelValue', next); emit('change', next)
  } else {
    emit('update:modelValue', id); emit('change', id); open.value = false
  }
}
function clear() { emit('update:modelValue', props.multiple ? [] : ''); emit('change', props.multiple ? [] : '') }
function onDocumentClick(event) { if (open.value && !root.value?.contains(event.target)) open.value = false }
function onDocumentKey(event) { if (event.key === 'Escape') open.value = false }
onMounted(() => { document.addEventListener('pointerdown', onDocumentClick); document.addEventListener('keydown', onDocumentKey) })
onBeforeUnmount(() => { document.removeEventListener('pointerdown', onDocumentClick); document.removeEventListener('keydown', onDocumentKey) })
</script>

<template>
  <div ref="root" class="smart-select" :class="{ open, disabled }">
    <button type="button" class="select-trigger" :disabled="disabled" @click="open = !open" :aria-expanded="open" aria-haspopup="listbox">
      <span v-if="loading" class="spinner"></span>
      <span v-else-if="!selectedIds.length" class="placeholder">{{ placeholder }}</span>
      <span v-else-if="!multiple" class="single-label">{{ labelOf(selectedIds[0]) }}</span>
      <span v-else class="chips">
        <span v-for="id in selectedIds.slice(0, 3)" :key="id" class="chip">{{ labelOf(id) }}<X :size="12" @click.stop="choose(id)" /></span>
        <span v-if="selectedIds.length > 3" class="chip count">+{{ selectedIds.length - 3 }}</span>
      </span>
      <ChevronDown :size="17" />
    </button>
    <div v-if="open" class="select-popover">
      <div class="select-search"><Search :size="16"/><input v-model="query" autofocus placeholder="Buscar…" /></div>
      <div class="select-options" role="listbox" :aria-multiselectable="multiple">
        <button v-for="option in filtered" :key="option.value ?? option.id" type="button" role="option" :aria-selected="selectedIds.includes(String(option.value ?? option.id))" class="select-option" @click="choose(option.value ?? option.id)">
          <span><strong>{{ option.label || option.name }}</strong><small v-if="option.subtitle || option.email">{{ option.subtitle || option.email }}</small></span>
          <Check v-if="selectedIds.includes(String(option.value ?? option.id))" :size="16" class="selected-check" />
        </button>
        <div v-if="!filtered.length" class="empty-state">{{ emptyText }}</div>
      </div>
      <button v-if="selectedIds.length" type="button" class="select-clear" @click="clear">Limpiar selección</button>
    </div>
  </div>
</template>

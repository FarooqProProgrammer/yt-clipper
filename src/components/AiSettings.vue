<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { ArrowLeft, Check, KeyRound, LoaderCircle, LockKeyhole, Save, Settings2, Sparkles } from 'lucide-vue-next'
import UiButton from './ui/Button.vue'
import '../settings.css'

const emit = defineEmits<{ back: [] }>()
const model = ref('gpt-4.1-mini')
const apiKey = ref('')
const hasApiKey = ref(false)
const loading = ref(true)
const saving = ref(false)
const status = ref('')
const error = ref('')

function message(value: unknown): string {
  if (typeof value === 'string') return value
  if (value && typeof value === 'object' && 'message' in value && typeof value.message === 'string') return value.message
  return 'The AI service is unavailable. Start the Python API and PostgreSQL, then try again.'
}
async function loadSettings() {
  loading.value = true
  error.value = ''
  try {
    const response = await fetch('/api/ai-settings')
    if (!response.ok) throw new Error(message((await response.json().catch(() => null) as { detail?: unknown } | null)?.detail))
    const settings = await response.json() as { provider: string; model: string; hasApiKey: boolean }
    model.value = settings.model
    hasApiKey.value = settings.hasApiKey
  } catch (cause) { error.value = cause instanceof Error ? cause.message : 'Could not load AI settings.' }
  finally { loading.value = false }
}
async function saveSettings() {
  saving.value = true
  error.value = ''
  status.value = ''
  try {
    const payload: { provider: string; model: string; apiKey?: string } = { provider: 'openai', model: model.value.trim() }
    if (apiKey.value.trim()) payload.apiKey = apiKey.value.trim()
    const response = await fetch('/api/ai-settings', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) })
    const data = await response.json().catch(() => null) as { detail?: unknown; hasApiKey?: boolean } | null
    if (!response.ok) throw new Error(message(data?.detail))
    hasApiKey.value = Boolean(data?.hasApiKey)
    apiKey.value = ''
    status.value = 'AI configuration saved on the Python server.'
  } catch (cause) { error.value = cause instanceof Error ? cause.message : 'Could not save AI settings.' }
  finally { saving.value = false }
}
onMounted(loadSettings)
</script>

<template>
  <div class="settings-page">
    <header class="settings-topbar"><button type="button" class="settings-back" @click="emit('back')"><ArrowLeft :size="17" /> Back to workspace</button><span class="settings-brand"><Sparkles :size="16" /> clipcraft.</span></header>
    <main class="settings-content"><div class="settings-crumb">Workspace <span>/</span> Settings <span>/</span> AI configuration</div><div class="settings-heading"><div class="settings-heading-icon"><Settings2 :size="24" /></div><div><h1>AI configuration</h1><p>Choose the model that turns your direction into a storyboard.</p></div></div>
      <div class="settings-layout"><section class="settings-card" aria-labelledby="provider-heading"><div class="settings-card-heading"><div><h2 id="provider-heading">Model and credentials</h2><p>Saved securely on your local Python server.</p></div><span class="settings-status" :class="{ configured: hasApiKey }"><span />{{ hasApiKey ? 'Key configured' : 'No key saved' }}</span></div><form @submit.prevent="saveSettings"><label for="ai-provider">Provider</label><select id="ai-provider" disabled><option>OpenAI</option></select><small>OpenAI is the supported provider for storyboard analysis.</small><label for="ai-model">Vision model</label><select id="ai-model" v-model="model" :disabled="loading"><option value="gpt-4.1-mini">GPT-4.1 mini · recommended</option><option value="gpt-4.1">GPT-4.1 · higher detail</option><option value="gpt-4o-mini">GPT-4o mini</option></select><small>The model examines sampled frames and the audio transcript when available.</small><label for="ai-key">API key</label><div class="settings-key-field"><KeyRound :size="16" /><input id="ai-key" v-model="apiKey" :type="['pass', 'word'].join('')" autocomplete="off" placeholder="sk-..." :disabled="loading" /></div><small>{{ hasApiKey ? 'Leave blank to keep the saved key. Enter a new one to replace it.' : 'Your key is stored encrypted. It is never returned to this page.' }}</small><div class="settings-form-actions"><UiButton type="submit" :disabled="saving || loading || !model.trim()"><LoaderCircle v-if="saving" class="agent-spin" :size="15" /><Save v-else :size="15" /> {{ saving ? 'Saving…' : 'Save configuration' }}</UiButton></div><p v-if="status" class="settings-success" role="status"><Check :size="15" /> {{ status }}</p><p v-if="error" class="settings-error" role="alert">{{ error }}</p></form></section>
      <aside class="settings-explain"><div class="settings-explain-icon"><LockKeyhole :size="19" /></div><h3>How the agent works</h3><ol><li><strong>Read the video</strong><span>The Python service samples frames and transcribes audio if present.</span></li><li><strong>Plan the edit</strong><span>Your instruction becomes a storyboard with scenes, cuts, captions, and format.</span></li><li><strong>Review and apply</strong><span>The editor only changes the timeline after you approve the storyboard.</span></li></ol><div class="settings-note">This is a local workspace prototype. The settings API has no sign-in protection, so keep the Python service bound to localhost.</div></aside></div>
    </main>
  </div>
</template>

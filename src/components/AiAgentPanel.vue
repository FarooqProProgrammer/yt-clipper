<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ArrowRight, Check, Clock3, Image, LoaderCircle, Send, Settings2, Sparkles, WandSparkles } from 'lucide-vue-next'
import UiButton from './ui/Button.vue'
import { draftStoryboard } from '../lib/storyboard'
import { normalizeAgentPlan, type AgentPlan } from '../lib/agentPlan'
import { searchAssets } from '../lib/api'
import '../agent.css'

const props = defineProps<{ videoFile: File | null; sourceDuration: number; sourceName: string }>()
const emit = defineEmits<{ apply: [plan: AgentPlan]; settings: [] }>()
const prompt = ref('')
const planning = ref(false)
const plan = ref<AgentPlan | null>(null)
const planMode = ref<'ai' | 'local' | null>(null)
const error = ref('')
const applied = ref(false)
const suggestions = [
  'Make a fast 9:16 teaser with a strong opening',
  'Find the most interesting moments and add short captions',
  'Create a calm story with a clear beginning and ending',
  'Add a licensed landscape image overlay near the start',
]
const totalPlanTime = computed(() => plan.value?.beats.reduce((total, beat) => total + beat.end - beat.start, 0) ?? 0)
watch(() => [props.videoFile, props.sourceDuration], () => {
  plan.value = null
  applied.value = false
  error.value = ''
})
function formatTime(seconds: number) {
  const time = Math.floor(Math.max(0, seconds))
  return `${String(Math.floor(time / 60)).padStart(2, '0')}:${String(time % 60).padStart(2, '0')}`
}
function wantsAssets(request: string) {
  return /overlay|b-?roll|asset|image|photo|stock|wikimedia|background|insert/i.test(request)
}
function assetQuery(request: string) {
  const cleaned = request
    .replace(/make|create|add|with|a|an|the|licensed|image|overlay|video|clip|storyboard|edit|please/gi, ' ')
    .replace(/\s+/g, ' ')
    .trim()
  return cleaned.slice(0, 80) || 'nature landscape'
}
async function attachOverlays(base: Record<string, unknown>, request: string): Promise<Record<string, unknown>> {
  if (!wantsAssets(request)) return { ...base, overlays: Array.isArray(base.overlays) ? base.overlays : [] }
  try {
    const assets = await searchAssets(assetQuery(request), 'image', 3)
    if (!assets.length) return { ...base, overlays: [] }
    const beats = Array.isArray(base.beats) ? base.beats as Array<{ start: number; end: number }> : []
    const first = beats[0]
    const start = first ? first.start : 0
    const end = first ? Math.min(first.end, start + Math.max(1.2, (first.end - first.start) * 0.55)) : 2
    const asset = assets[0]!
    return {
      ...base,
      overlays: [{
        id: asset.id,
        kind: asset.kind === 'video' ? 'video' : 'image',
        label: asset.title.replace(/^File:/, '').slice(0, 60),
        url: asset.url,
        start,
        end,
        position: 'top-right',
        attribution: asset.attribution || asset.license,
      }],
    }
  } catch {
    return { ...base, overlays: [] }
  }
}
async function planEdit() {
  const request = prompt.value.trim()
  if (!request) { error.value = 'Describe the edit you want first.'; return }
  if (!props.sourceDuration) { error.value = 'Load a video before asking for a storyboard.'; return }
  planning.value = true
  error.value = ''
  applied.value = false
  plan.value = null
  try {
    let file = props.videoFile
    if (!file) {
      const response = await fetch('/demo-flower.mp4')
      if (!response.ok) throw new Error('Sample video could not be loaded')
      file = new File([await response.blob()], 'demo-flower.mp4', { type: 'video/mp4' })
    }
    const body = new FormData()
    body.append('video', file)
    body.append('prompt', request)
    const response = await fetch('/api/storyboard', { method: 'POST', body })
    if (!response.ok) {
      const details = await response.json().catch(() => null) as { detail?: string | { code?: string; message?: string } } | null
      const detail = details?.detail
      const code = detail && typeof detail === 'object' ? detail.code : undefined
      const message = typeof detail === 'string' ? detail : detail && typeof detail === 'object' ? detail.message : undefined
      if ([502, 503, 504].includes(response.status) || code === 'ai_not_configured') throw new Error('AI service unavailable')
      throw new Error(message || `AI request failed (${response.status})`)
    }
    const raw = await attachOverlays(await response.json() as Record<string, unknown>, request)
    plan.value = normalizeAgentPlan({
      ...raw,
      volume: typeof raw.volume === 'number' ? raw.volume : 85,
      muted: Boolean(raw.muted),
    }, props.sourceDuration)
    planMode.value = 'ai'
  } catch (cause) {
    if (cause instanceof TypeError || (cause instanceof Error && cause.message === 'AI service unavailable')) {
      const draft = draftStoryboard(request, props.sourceDuration)
      const withAssets = await attachOverlays({ ...draft, volume: 85, muted: false }, request)
      plan.value = normalizeAgentPlan(withAssets, props.sourceDuration)
      planMode.value = 'local'
      error.value = 'AI is unavailable. This is a timing draft based on video length, not an analysis of its content. Configure AI in Settings for content-aware edits.'
    } else {
      error.value = cause instanceof Error ? cause.message : 'Could not create a storyboard.'
    }
  } finally { planning.value = false }
}
function applyPlan() {
  if (!plan.value) return
  emit('apply', plan.value)
  applied.value = true
}
</script>

<template>
  <div class="agent-panel">
    <div class="agent-head"><div class="agent-icon"><Sparkles :size="17" /></div><div><h2>AI editor</h2><p>Your creative co-pilot</p></div><button class="agent-settings" type="button" aria-label="AI settings" @click="emit('settings')"><Settings2 :size="16" /></button></div>
    <div class="agent-scroll">
      <div class="agent-intro"><div class="agent-orbit"><WandSparkles :size="22" /></div><h3>What should we make?</h3><p>Tell me the story you want from <strong>{{ sourceName }}</strong>. I’ll plan cuts, captions, audio, and licensed overlays.</p></div>
      <div v-if="!plan" class="agent-suggestions"><span>Try asking</span><button v-for="suggestion in suggestions" :key="suggestion" type="button" @click="prompt = suggestion">{{ suggestion }} <ArrowRight :size="12" /></button></div>
      <template v-if="plan">
        <div class="agent-response">
          <div class="agent-response-heading"><span class="agent-mini-icon"><Sparkles :size="13" /></span><strong>{{ planMode === 'ai' ? 'Your edit plan' : 'Local timing draft' }}</strong><span class="agent-tag" :class="planMode">{{ planMode === 'ai' ? 'AI' : 'DRAFT' }}</span></div>
          <p>{{ plan.summary }}</p>
          <p v-if="plan.warnings?.includes('no_transcript')" class="agent-warning" role="note">No audio transcript — storyboard is based on frames only.</p>
          <div class="agent-summary"><span><Clock3 :size="12" /> {{ formatTime(totalPlanTime) }}</span><span>{{ plan.aspectRatio }}</span><span>{{ plan.beats.length }} scenes</span><span v-if="plan.overlays.length"><Image :size="12" /> {{ plan.overlays.length }} overlays</span><span>{{ plan.muted ? 'Muted' : `${plan.volume}% vol` }}</span></div>
        </div>
        <div class="agent-scenes">
          <div v-for="(beat, index) in plan.beats" :key="beat.id" class="agent-scene">
            <div class="agent-scene-index">{{ String(index + 1).padStart(2, '0') }}</div>
            <div class="agent-scene-body"><div><strong>{{ beat.title }}</strong><time>{{ formatTime(beat.start) }} – {{ formatTime(beat.end) }}</time></div><p>{{ beat.purpose }}</p><div v-if="beat.caption" class="agent-caption">“{{ beat.caption }}”</div></div>
          </div>
        </div>
        <div v-if="plan.overlays.length" class="agent-overlays">
          <div v-for="overlay in plan.overlays" :key="overlay.id" class="agent-overlay-card">
            <img :src="overlay.url" :alt="overlay.label" loading="lazy" />
            <div><strong>{{ overlay.label }}</strong><span>{{ formatTime(overlay.start) }} – {{ formatTime(overlay.end) }} · {{ overlay.position }}</span><small v-if="overlay.attribution">{{ overlay.attribution }}</small></div>
          </div>
        </div>
        <UiButton class="agent-apply" type="button" :disabled="applied" @click="applyPlan"><Check v-if="applied" :size="15" /><WandSparkles v-else :size="15" /> {{ applied ? 'Applied to timeline' : 'Apply complete edit' }}</UiButton>
        <p class="agent-review-note">Cuts, captions, overlays, and volume land on the timeline. Undo anytime.</p>
      </template>
      <p v-if="error" class="agent-error" role="status">{{ error }}</p>
    </div>
    <form class="agent-composer" @submit.prevent="planEdit"><label for="agent-prompt">Describe your edit</label><textarea id="agent-prompt" v-model="prompt" :disabled="planning" placeholder="Make a 30-second vertical highlight with an energetic opening..." rows="3" maxlength="1000" /><div class="agent-composer-bottom"><span>{{ prompt.length }}/1000</span><UiButton size="sm" type="submit" :disabled="planning || !prompt.trim()"><LoaderCircle v-if="planning" class="agent-spin" :size="14" /><Send v-else :size="14" /> {{ planning ? 'Planning…' : 'Plan edit' }}</UiButton></div></form>
  </div>
</template>

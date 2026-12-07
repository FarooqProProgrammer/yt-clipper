<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import {
  ArrowDownToLine, ArrowLeft, ArrowRight, Check, ChevronDown,
  Film, Image, Maximize2, MoreHorizontal, Music2, Pause, Play, Plus, Redo2, Save, Scissors,
  Settings2, SkipBack, SkipForward, Sparkles, Trash2, Type, Undo2, Upload, Volume2, VolumeX,
} from 'lucide-vue-next'
import UiButton from './ui/Button.vue'
import AiAgentPanel from './AiAgentPanel.vue'
import { applyAgentPlan, type AgentOverlay, type AgentPlan } from '../lib/agentPlan'
import { ApiOfflineError, fetchProjectJobs, findActiveRender, saveProject, startRender, type ServerJob, type ServerProject } from '../lib/api'
import { pollJob, type PollController } from '../lib/jobPoller'
import { createHistory, pushHistory, redo, undo, type EditorHistory, type EditorSnapshot } from '../lib/history'
import { parseEditorTimeline, toSavePayload } from '../lib/mappers'
import '../editor.css'
import { duration, locateTime, moveSegment, removeSegment, splitAt, timelineFingerprint, trimSegment, type Segment } from '../lib/timeline'

type Ratio = '16:9' | '9:16' | '1:1' | '4:5'
type Caption = { id: string; text: string; start: number; end: number; color: string; size: number; position: 'center' | 'bottom' }
const props = withDefaults(defineProps<{
  projectId?: string
  projectTitle?: string
  projectImage?: string
  mediaUrl?: string
  initialProject?: ServerProject | null
}>(), {
  projectId: '',
  projectTitle: 'Untitled project',
  projectImage: '',
  mediaUrl: '',
  initialProject: null,
})
const emit = defineEmits<{ close: []; settings: []; saved: [project: ServerProject] }>()
const video = ref<HTMLVideoElement | null>(null)
const fileInput = ref<HTMLInputElement | null>(null)
const videoSrc = ref('/demo-flower.mp4')
const sourceName = ref('Flower study · sample video')
const sourceFile = ref<File | null>(null)
const rightTab = ref<'agent' | 'inspector'>('agent')
const sourceDuration = ref(0)
const segments = ref<Segment[]>([])
const selectedId = ref<string | null>(null)
const playhead = ref(0)
const isPlaying = ref(false)
const ratio = ref<Ratio>('16:9')
const panel = ref<'Media' | 'Text' | 'Audio'>('Media')
const captions = ref<Caption[]>([])
const overlays = ref<AgentOverlay[]>([])
const selectedCaptionId = ref<string | null>(null)
const muted = ref(false)
const volume = ref(85)
const toast = ref('')
const exporting = ref(false)
const exportProgress = ref(0)
const exportCancelled = ref(false)
const history = ref<EditorHistory | null>(null)
const saving = ref(false)
const saveLabel = ref('Local preview')
const skipNextMetadataReset = ref(false)
let objectUrl: string | null = null
let recorder: MediaRecorder | null = null
let animationFrame = 0
let audioContext: AudioContext | null = null
let audioDestination: MediaStreamAudioDestinationNode | null = null
let speakerGain: GainNode | null = null
let toastTimer: ReturnType<typeof setTimeout> | undefined
// Must outlast what the server may legitimately take: a 30-min source with the 1800 s FFmpeg timeout,
// plus queueing and stale-lock recovery after a worker restart. Giving up earlier invites duplicate renders.
const RENDER_TIMEOUT_MS = 35 * 60_000
const renderJob = ref<ServerJob | null>(null)
const renderDialogOpen = ref(false)
const renderStarting = ref(false)
// Fingerprint of the timeline that was saved for the current render job ('' = unknown, shown as out of date).
const renderFingerprint = ref('')
// Timeline fingerprint each render started from this editor will read. Reset to unknown ('') once a
// different timeline is saved, because a render that is still queued then may read either version.
const renderFingerprints = new Map<string, string>()
let renderPoller: PollController | null = null
// Set on unmount: async export steps that resolve afterwards must not start a poller nobody can stop.
let disposed = false
let renderTimeout: ReturnType<typeof setTimeout> | undefined

const total = computed(() => duration(segments.value))
const selected = computed(() => segments.value.find((segment) => segment.id === selectedId.value) ?? null)
const selectedCaption = computed(() => captions.value.find((caption) => caption.id === selectedCaptionId.value) ?? null)
const activeCaption = computed(() => captions.value.find((caption) => playhead.value >= caption.start && playhead.value < caption.end) ?? null)
const activeOverlay = computed(() => overlays.value.find((overlay) => playhead.value >= overlay.start && playhead.value < overlay.end) ?? null)
const frameStyle = computed(() => ({ aspectRatio: ratio.value.replace(':', ' / ') }))
const timelinePercent = computed(() => total.value ? Math.min(100, playhead.value / total.value * 100) : 0)
const canUndo = computed(() => Boolean(history.value?.canUndo))
const canRedo = computed(() => Boolean(history.value?.canRedo))
const projectName = ref(props.projectTitle)

function snapshot(): EditorSnapshot {
  return {
    segments: segments.value.map((segment) => ({ ...segment })),
    captions: captions.value.map((caption) => ({ ...caption })),
    overlays: overlays.value.map((overlay) => ({ ...overlay })),
    ratio: ratio.value,
    volume: volume.value,
    muted: muted.value,
  }
}
function applySnapshot(next: EditorSnapshot) {
  segments.value = next.segments.map((segment) => ({ ...segment }))
  captions.value = next.captions.map((caption) => ({ ...caption }))
  overlays.value = next.overlays.map((overlay) => ({ ...overlay }))
  ratio.value = next.ratio
  volume.value = next.volume
  muted.value = next.muted
  selectedCaptionId.value = null
  selectedId.value = segments.value[0]?.id ?? null
  if (video.value) video.value.volume = muted.value ? 0 : volume.value / 100
}
function resetHistory() {
  history.value = createHistory(snapshot())
}
function commitHistory() {
  if (!history.value) { resetHistory(); return }
  history.value = pushHistory(history.value, snapshot())
}

function formatTime(seconds: number) {
  const value = Math.max(0, Math.floor(seconds))
  const minutes = Math.floor(value / 60)
  return `${String(minutes).padStart(2, '0')}:${String(value % 60).padStart(2, '0')}`
}
function notify(message: string) {
  toast.value = message
  if (toastTimer) clearTimeout(toastTimer)
  toastTimer = setTimeout(() => { toast.value = '' }, 4000)
}
function onLoaded() {
  const element = video.value
  if (!element || !Number.isFinite(element.duration) || element.duration <= 0) {
    notify('This video has no usable duration. Try an MP4 or WebM file.')
    return
  }
  sourceDuration.value = element.duration
  if (skipNextMetadataReset.value) {
    skipNextMetadataReset.value = false
    if (!segments.value.length) {
      segments.value = [{ id: crypto.randomUUID(), start: 0, end: element.duration }]
      selectedId.value = segments.value[0]!.id
    }
    element.volume = muted.value ? 0 : volume.value / 100
    seek(0)
    if (!history.value) resetHistory()
    return
  }
  segments.value = [{ id: crypto.randomUUID(), start: 0, end: element.duration }]
  selectedId.value = segments.value[0]!.id
  playhead.value = 0
  element.volume = muted.value ? 0 : volume.value / 100
  element.currentTime = 0
  resetHistory()
}

function hydrateFromServer(project: ServerProject) {
  const parsed = parseEditorTimeline(project)
  pause()
  if (objectUrl) {
    URL.revokeObjectURL(objectUrl)
    objectUrl = null
  }
  skipNextMetadataReset.value = true
  projectName.value = parsed.title
  videoSrc.value = parsed.mediaUrl || '/demo-flower.mp4'
  sourceName.value = parsed.title
  sourceFile.value = null
  sourceDuration.value = parsed.durationSec || sourceDuration.value
  segments.value = parsed.segments.length
    ? parsed.segments
    : (parsed.durationSec > 0 ? [{ id: crypto.randomUUID(), start: 0, end: parsed.durationSec }] : [])
  captions.value = parsed.captions
  overlays.value = parsed.overlays
  ratio.value = parsed.ratio
  volume.value = parsed.volume
  muted.value = parsed.muted
  selectedId.value = segments.value[0]?.id ?? null
  selectedCaptionId.value = null
  saveLabel.value = 'Saved project'
  resetHistory()
  if (video.value?.readyState) onLoaded()
}

function currentSavePayload() {
  return toSavePayload({
    title: projectName.value,
    segments: segments.value,
    captions: captions.value,
    overlays: overlays.value,
    ratio: ratio.value,
    volume: volume.value,
    muted: muted.value,
  })
}

type SaveOutcome = { ok: true } | { ok: false; reason: string }

function saveFailureReason(cause: unknown): string {
  if (cause instanceof TypeError) return 'the server could not be reached'
  if (cause instanceof Error && cause.message === 'project_save_failed') return 'the server rejected the save'
  return cause instanceof Error && cause.message ? cause.message : 'unknown error'
}

async function saveCurrentProject(): Promise<SaveOutcome> {
  if (!props.projectId) {
    notify('Open a saved project or import one to persist edits.')
    return { ok: false, reason: 'no saved project' }
  }
  if (!segments.value.length) {
    notify('Add at least one clip before saving.')
    return { ok: false, reason: 'no clips on the timeline' }
  }
  saving.value = true
  try {
    const payload = currentSavePayload()
    const savedFingerprint = timelineFingerprint(payload.timeline)
    const saved = await saveProject(props.projectId, payload)
    for (const [jobId, known] of renderFingerprints) {
      if (known !== savedFingerprint) renderFingerprints.set(jobId, '')
    }
    saveLabel.value = 'Saved just now'
    emit('saved', saved)
    notify('Project saved.')
    return { ok: true }
  } catch (cause) {
    const reason = saveFailureReason(cause)
    notify(`Could not save project: ${reason}.`)
    return { ok: false, reason }
  } finally {
    saving.value = false
  }
}

watch(() => props.initialProject, (project) => {
  if (!project) return
  hydrateFromServer(project)
  void reattachRenderOnOpen(project)
}, { immediate: true })

async function activeRenderFor(projectId: string): Promise<ServerJob | null> {
  try {
    return findActiveRender(await fetchProjectJobs(projectId))
  } catch {
    return null
  }
}

// Reopening a project whose render is still in flight shows its progress instead of offering a duplicate.
async function reattachRenderOnOpen(project: ServerProject) {
  if (!project.id || renderJob.value) return
  // Captured synchronously right after hydration, i.e. the saved timeline. (Not via the
  // `currentFingerprint` computed: this runs from an immediate watcher before it is declared.)
  const hydrated = timelineFingerprint(currentSavePayload().timeline)
  const job = await activeRenderFor(project.id)
  if (!job || renderJob.value || renderStarting.value || props.initialProject?.id !== project.id) return
  // A queued render reads the saved timeline when it starts; a running one did so too if the project
  // has not been saved since it was enqueued. Otherwise the timeline it used is unknown.
  const savedBefore = project.updatedAt && job.createdAt && Date.parse(project.updatedAt) <= Date.parse(job.createdAt)
  renderFingerprint.value = job.status === 'queued' || savedBefore ? hydrated : ''
  trackRender(job)
}

onMounted(() => {
  if (!props.initialProject && props.mediaUrl) {
    skipNextMetadataReset.value = true
    videoSrc.value = props.mediaUrl
  }
})
function loadFile(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  if (!file.type.startsWith('video/')) { notify('Choose a video file to edit.'); input.value = ''; return }
  pause()
  if (objectUrl) URL.revokeObjectURL(objectUrl)
  objectUrl = URL.createObjectURL(file)
  videoSrc.value = objectUrl
  segments.value = []
  selectedId.value = null
  playhead.value = 0
  sourceName.value = file.name
  sourceFile.value = file
  projectName.value = file.name.replace(/\.[^.]+$/, '')
  captions.value = []
  overlays.value = []
  selectedCaptionId.value = null
  history.value = null
  input.value = ''
  notify('Video loaded. Split, trim, and add text on the timeline.')
}
function useSample() {
  const alreadySample = videoSrc.value === '/demo-flower.mp4'
  pause()
  if (objectUrl) URL.revokeObjectURL(objectUrl)
  objectUrl = null
  videoSrc.value = '/demo-flower.mp4'
  segments.value = []
  selectedId.value = null
  playhead.value = 0
  sourceName.value = 'Flower study · sample video'
  sourceFile.value = null
  projectName.value = 'Flower study'
  captions.value = []
  overlays.value = []
  selectedCaptionId.value = null
  history.value = null
  if (alreadySample && video.value?.readyState) onLoaded()
}
function seek(time: number) {
  const position = locateTime(segments.value, time)
  if (!position || !video.value) return
  playhead.value = Math.max(0, Math.min(time, total.value))
  selectedId.value = segments.value[position.index]!.id
  video.value.currentTime = Math.min(position.sourceTime, Math.max(0, sourceDuration.value - .001))
}
async function togglePlay() {
  if (!video.value || !segments.value.length) return
  if (isPlaying.value) { pause(); return }
  if (playhead.value >= total.value - .05) seek(0)
  try { await video.value.play(); isPlaying.value = true }
  catch { notify('This video cannot be played in your browser.') }
}
function pause() { video.value?.pause(); isPlaying.value = false }
function onTimeUpdate() {
  const element = video.value
  if (!element || !segments.value.length) return
  const position = locateTime(segments.value, playhead.value)
  if (!position) return
  const current = segments.value[position.index]!
  const prior = duration(segments.value.slice(0, position.index))
  if (isPlaying.value && element.currentTime >= current.end - .04) {
    if (position.index + 1 < segments.value.length) {
      const next = segments.value[position.index + 1]!
      playhead.value = prior + current.end - current.start
      selectedId.value = next.id
      element.currentTime = next.start
      void element.play()
    } else { playhead.value = total.value; pause(); if (exporting.value) finishExport() }
  } else if (element.currentTime >= current.start - .05 && element.currentTime <= current.end + .05) {
    playhead.value = Math.max(0, Math.min(total.value, prior + element.currentTime - current.start))
  }
  if (exporting.value) exportProgress.value = total.value ? playhead.value / total.value * 100 : 0
}
function onEnded() { playhead.value = total.value; pause(); if (exporting.value) finishExport() }
function editSplit() {
  if (!segments.value.length) return
  pause()
  const next = splitAt(segments.value, playhead.value, crypto.randomUUID())
  if (next === segments.value) { notify('Move the playhead inside a clip to split it.'); return }
  segments.value = next
  commitHistory()
  seek(playhead.value)
  notify('Clip split at the playhead.')
}
function editDelete() {
  if (!selected.value) return
  pause()
  const index = segments.value.findIndex((segment) => segment.id === selectedId.value)
  segments.value = removeSegment(segments.value, selectedId.value!)
  commitHistory()
  if (segments.value.length) seek(Math.min(duration(segments.value.slice(0, index)), total.value))
  else { selectedId.value = null; playhead.value = 0 }
}
function editTrim(edge: 'start' | 'end', event: Event) {
  if (!selected.value) return
  pause()
  const value = Number((event.target as HTMLInputElement).value)
  if (!Number.isFinite(value)) return
  const prior = duration(segments.value.slice(0, segments.value.findIndex((segment) => segment.id === selectedId.value)))
  segments.value = trimSegment(segments.value, selectedId.value!, edge, value)
  commitHistory()
  seek(Math.min(prior, total.value))
}
function editMove(direction: -1 | 1) {
  if (!selected.value) return
  pause()
  segments.value = moveSegment(segments.value, selected.value.id, direction)
  commitHistory()
  const index = segments.value.findIndex((segment) => segment.id === selectedId.value)
  seek(duration(segments.value.slice(0, index)))
}
function clickTimeline(event: MouseEvent) {
  const rect = (event.currentTarget as HTMLElement).getBoundingClientRect()
  seek((event.clientX - rect.left) / rect.width * total.value)
}
function addCaption() {
  if (!segments.value.length) return
  const start = Math.min(playhead.value, Math.max(0, total.value - .5))
  const caption: Caption = { id: crypto.randomUUID(), text: 'Your story starts here', start, end: Math.min(total.value, start + 3), color: '#ffffff', size: 44, position: 'bottom' }
  captions.value.push(caption)
  selectedCaptionId.value = caption.id
  panel.value = 'Text'
  commitHistory()
  seek(start)
}
function updateCaption(edge: 'start' | 'end', event: Event) {
  if (!selectedCaption.value) return
  const value = Number((event.target as HTMLInputElement).value)
  if (!Number.isFinite(value)) return
  if (edge === 'start') selectedCaption.value.start = Math.max(0, Math.min(value, selectedCaption.value.end - .1))
  else selectedCaption.value.end = Math.min(total.value, Math.max(value, selectedCaption.value.start + .1))
  commitHistory()
}
function removeCaption() {
  captions.value = captions.value.filter((caption) => caption.id !== selectedCaptionId.value)
  selectedCaptionId.value = null
  commitHistory()
}
function applyAgentEdit(plan: AgentPlan) {
  if (!sourceDuration.value) return
  pause()
  if (!history.value) resetHistory()
  const edits = applyAgentPlan(plan)
  segments.value = edits.segments.map((segment) => ({ ...segment, id: crypto.randomUUID() }))
  captions.value = edits.captions.map((caption) => ({
    ...caption, id: crypto.randomUUID(), color: '#ffffff', size: 44, position: 'bottom' as const,
  }))
  overlays.value = edits.overlays.map((overlay) => ({ ...overlay }))
  selectedCaptionId.value = null
  ratio.value = edits.ratio
  volume.value = edits.volume
  muted.value = edits.muted
  if (video.value) video.value.volume = muted.value ? 0 : volume.value / 100
  commitHistory()
  seek(0)
  notify(`Edit applied: ${segments.value.length} scenes, ${captions.value.length} captions, ${overlays.value.length} overlays.`)
}
function undoEdit() {
  if (!history.value?.canUndo) return
  pause()
  history.value = undo(history.value)
  applySnapshot(history.value.present)
  seek(0)
  notify('Undid last edit.')
}
function redoEdit() {
  if (!history.value?.canRedo) return
  pause()
  history.value = redo(history.value)
  applySnapshot(history.value.present)
  seek(0)
  notify('Redid edit.')
}
function setVolume(event: Event) {
  volume.value = Number((event.target as HTMLInputElement).value)
  if (video.value) video.value.volume = muted.value ? 0 : volume.value / 100
  commitHistory()
}
function toggleMute() {
  muted.value = !muted.value
  if (video.value) video.value.volume = muted.value ? 0 : volume.value / 100
  commitHistory()
}
function drawFrame(canvas: HTMLCanvasElement) {
  const element = video.value
  const context = canvas.getContext('2d')
  if (!element || !context) return
  context.fillStyle = '#09090b'
  context.fillRect(0, 0, canvas.width, canvas.height)
  if (element.readyState >= 2 && element.videoWidth && element.videoHeight) {
    const scale = Math.max(canvas.width / element.videoWidth, canvas.height / element.videoHeight)
    const width = element.videoWidth * scale, height = element.videoHeight * scale
    context.drawImage(element, (canvas.width - width) / 2, (canvas.height - height) / 2, width, height)
  }
  const overlay = activeOverlay.value
  if (overlay?.kind === 'image') {
    const image = new window.Image()
    image.crossOrigin = 'anonymous'
    image.src = overlay.url
    if (image.complete && image.naturalWidth) {
      const box = Math.min(canvas.width, canvas.height) * 0.28
      const inset = canvas.width * 0.04
      const positions: Record<string, [number, number]> = {
        center: [(canvas.width - box) / 2, (canvas.height - box) / 2],
        'top-left': [inset, inset],
        'top-right': [canvas.width - box - inset, inset],
        'bottom-left': [inset, canvas.height - box - inset],
        'bottom-right': [canvas.width - box - inset, canvas.height - box - inset],
      }
      const [x, y] = positions[overlay.position] ?? positions.center!
      context.drawImage(image, x, y, box, box)
    }
  }
  const caption = activeCaption.value
  if (!caption?.text.trim()) return
  const fontSize = caption.size * canvas.height / 720
  context.font = `700 ${fontSize}px Manrope, Arial, sans-serif`
  context.textAlign = 'center'
  context.textBaseline = 'middle'
  const words = caption.text.trim().split(/\s+/)
  const lines: string[] = []
  let line = ''
  for (const word of words) {
    const candidate = line ? `${line} ${word}` : word
    if (line && context.measureText(candidate).width > canvas.width * .82) { lines.push(line); line = word }
    else line = candidate
  }
  if (line) lines.push(line)
  const lineHeight = fontSize * 1.22
  const centerY = caption.position === 'center' ? canvas.height / 2 : canvas.height * .82
  const height = lines.length * lineHeight + fontSize * .7
  context.fillStyle = '#000000a8'
  context.beginPath()
  context.roundRect(canvas.width * .07, centerY - height / 2, canvas.width * .86, height, 12)
  context.fill()
  context.fillStyle = caption.color
  lines.forEach((text, index) => context.fillText(text, canvas.width / 2, centerY + (index - (lines.length - 1) / 2) * lineHeight))
}
const renderActive = computed(() => renderJob.value?.status === 'queued' || renderJob.value?.status === 'running')
const renderResult = computed(() => {
  const result = renderJob.value?.status === 'completed' ? renderJob.value.result : null
  const outputUrl = typeof result?.outputUrl === 'string' ? result.outputUrl : ''
  const warnings = Array.isArray(result?.warnings) ? result.warnings as unknown[] : []
  return outputUrl ? { outputUrl, overlaysSkipped: warnings.includes('overlays_skipped') } : null
})
const currentFingerprint = computed(() => timelineFingerprint(currentSavePayload().timeline))
const renderStale = computed(() => renderJob.value?.status === 'completed' && renderFingerprint.value !== currentFingerprint.value)
function stopRenderPoll() {
  renderPoller?.stop()
  renderPoller = null
  if (renderTimeout) clearTimeout(renderTimeout)
  renderTimeout = undefined
}
function onRenderUpdate(job: ServerJob) {
  if (job.status === 'completed' && typeof job.result?.outputUrl !== 'string') job = { ...job, status: 'failed', error: 'The server finished without a video file.' }
  renderJob.value = job
  if (job.status !== 'completed' && job.status !== 'failed') return
  stopRenderPoll()
  if (renderDialogOpen.value) return
  if (job.status === 'failed') notify('Server export failed. Click Export video to try again.')
  else if (renderStale.value) notify('Server export finished, but you have edited since. Click Export video to render the latest version.')
  else notify('Server export finished. Click Export video to download.')
}
function trackRender(job: ServerJob) {
  if (disposed) return
  stopRenderPoll()
  renderJob.value = job
  renderPoller = pollJob(job.id, onRenderUpdate, { timeoutMs: RENDER_TIMEOUT_MS })
  // pollJob stops silently on timeout; surface it so the dialog never spins forever.
  renderTimeout = setTimeout(() => {
    if (!renderActive.value || !renderJob.value) return
    onRenderUpdate({ ...renderJob.value, status: 'failed', error: 'The server render did not finish in time.' })
  }, RENDER_TIMEOUT_MS + 5_000)
}
async function exportVideo() {
  if (exporting.value || renderStarting.value || !segments.value.length) return
  // A render is in progress, or finished for the current edit: reopen its dialog instead of starting another.
  if (renderJob.value && renderJob.value.status !== 'failed' && !renderStale.value) { renderDialogOpen.value = true; return }
  // A finished render of an earlier edit is out of date: drop it and render the current edit.
  if (renderStale.value) { stopRenderPoll(); renderJob.value = null }
  // Local uploads only exist in this tab, so the server cannot render them.
  if (!props.projectId || sourceFile.value) { await exportInBrowser(); return }
  renderStarting.value = true
  try {
    // Computed in the same synchronous step that builds the save payload, so it matches what the worker renders.
    const fingerprint = currentFingerprint.value
    const saved = await saveCurrentProject()
    if (disposed) return
    if (!saved.ok) {
      notify(`Could not save the project (${saved.reason}), so exporting in the browser instead.`)
      await exportInBrowser()
      return
    }
    // Re-attach to a render that is still queued/running (e.g. after the UI gave up waiting) instead of
    // enqueuing a duplicate. A queued one will read the timeline just saved.
    const active = await activeRenderFor(props.projectId)
    if (disposed) return
    const job = active ?? await startRender(props.projectId)
    if (disposed) return
    // A running render already read the timeline: known only if every save since it was enqueued matched.
    if (!active || active.status === 'queued') renderFingerprints.set(job.id, fingerprint)
    renderFingerprint.value = renderFingerprints.get(job.id) ?? ''
    renderDialogOpen.value = true
    trackRender(job)
  } catch (cause) {
    if (disposed) return
    if (cause instanceof ApiOfflineError) { await exportInBrowser(); return }
    notify(cause instanceof Error ? cause.message : 'Server export could not start.')
  } finally {
    renderStarting.value = false
  }
}
function closeRenderDialog() {
  renderDialogOpen.value = false
  if (renderJob.value?.status === 'failed') renderJob.value = null
}
function renderAgain() {
  stopRenderPoll()
  renderJob.value = null
  renderDialogOpen.value = false
  void exportVideo()
}
function switchToBrowserExport() {
  // Keep a completed render (its download link stays reachable); drop a failed one.
  if (renderJob.value?.status === 'failed') renderJob.value = null
  renderDialogOpen.value = false
  void exportInBrowser()
}
async function exportInBrowser() {
  const element = video.value
  if (!element || !segments.value.length || exporting.value) return
  const mime = ['video/webm;codecs=vp9,opus', 'video/webm;codecs=vp8,opus', 'video/webm', 'video/mp4'].find((type) => MediaRecorder.isTypeSupported(type))
  if (!mime || !HTMLCanvasElement.prototype.captureStream) { notify('This browser cannot export video. Try Chrome or Edge.'); return }
  pause()
  exporting.value = true
  exportCancelled.value = false
  exportProgress.value = 0
  const [w, h] = ratio.value.split(':').map(Number)
  const canvas = document.createElement('canvas')
  canvas.width = Math.round(720 * (w! / h!))
  canvas.height = 720
  const stream = canvas.captureStream(30)
  try {
    if (!audioContext) {
      audioContext = new AudioContext()
      const source = audioContext.createMediaElementSource(element)
      audioDestination = audioContext.createMediaStreamDestination()
      speakerGain = audioContext.createGain()
      source.connect(audioDestination)
      source.connect(speakerGain)
      speakerGain.connect(audioContext.destination)
    }
    audioDestination?.stream.getAudioTracks().forEach((track) => stream.addTrack(track.clone()))
    await audioContext?.resume()
    if (speakerGain) speakerGain.gain.value = 0
    const chunks: BlobPart[] = []
    recorder = new MediaRecorder(stream, { mimeType: mime, videoBitsPerSecond: 3_000_000 })
    recorder.ondataavailable = (event) => { if (event.data.size) chunks.push(event.data) }
    recorder.onstop = () => {
      stream.getTracks().forEach((track) => track.stop())
      if (!exportCancelled.value && chunks.length) {
        const blob = new Blob(chunks, { type: mime })
        const href = URL.createObjectURL(blob)
        const link = document.createElement('a')
        link.href = href
        link.download = `${projectName.value || 'clipcraft-edit'}.${mime.includes('mp4') ? 'mp4' : 'webm'}`
        link.click()
        setTimeout(() => URL.revokeObjectURL(href), 60_000)
        notify('Export complete. Your video is downloading.')
      }
      exporting.value = false
      if (speakerGain) speakerGain.gain.value = 1
    }
    recorder.start(250)
    seek(0)
    const draw = () => { drawFrame(canvas); if (exporting.value) animationFrame = requestAnimationFrame(draw) }
    draw()
    await element.play()
    isPlaying.value = true
  } catch (cause) {
    cancelExport()
    notify(cause instanceof Error ? `Export failed: ${cause.message}` : 'Export could not start.')
  }
}
function finishExport() {
  cancelAnimationFrame(animationFrame)
  if (recorder?.state === 'recording') recorder.stop()
  pause()
}
function cancelExport() {
  exportCancelled.value = true
  finishExport()
  exporting.value = false
  if (speakerGain) speakerGain.gain.value = 1
}
onBeforeUnmount(() => {
  disposed = true
  cancelExport()
  stopRenderPoll()
  if (objectUrl) URL.revokeObjectURL(objectUrl)
  if (toastTimer) clearTimeout(toastTimer)
  void audioContext?.close()
})
</script>

<template>
  <div class="editor-shell">
    <header class="editor-topbar">
      <div class="editor-top-left"><button class="editor-icon" type="button" aria-label="Back to dashboard" @click="emit('close')"><ArrowLeft :size="17" /></button><span class="editor-top-divider" /><div class="editor-brand"><Scissors :size="15" /> clipcraft<span>.</span></div><span class="editor-top-divider" /><input v-model="projectName" aria-label="Project name" class="editor-title" /><ChevronDown :size="14" class="editor-muted" /><span class="saved-indicator"><Check :size="12" /> {{ saveLabel }}</span></div>
      <div class="editor-top-right"><span class="editor-session">Your editing studio</span><UiButton size="sm" variant="outline" type="button" :disabled="!projectId || saving || exporting" @click="saveCurrentProject"><Save :size="15" /> {{ saving ? 'Saving…' : 'Save' }}</UiButton><UiButton size="sm" type="button" :disabled="!segments.length || exporting || renderStarting" @click="exportVideo"><ArrowDownToLine :size="15" /> {{ renderStarting ? 'Starting export…' : renderActive ? `Rendering ${Math.floor(renderJob?.progress ?? 0)}%` : 'Export video' }}</UiButton></div>
    </header>

    <div class="editor-workspace">
      <nav class="editor-rail" aria-label="Editor tools"><button v-for="item in [{ name: 'Media', icon: Film }, { name: 'Text', icon: Type }, { name: 'Audio', icon: Music2 }]" :key="item.name" type="button" :class="{ selected: panel === item.name }" @click="panel = item.name as 'Media' | 'Text' | 'Audio'"><component :is="item.icon" :size="19" /><span>{{ item.name }}</span></button></nav>
      <aside class="editor-assets">
        <template v-if="panel === 'Media'"><div class="editor-panel-heading"><h2>Media</h2><button class="editor-icon" type="button" aria-label="More media options" @click="notify('Upload a video or use the sample.')"><MoreHorizontal :size="17" /></button></div><p class="editor-panel-description">Your source video and project assets.</p><button class="editor-upload" type="button" @click="fileInput?.click()"><Upload :size="18" /><strong>Upload video</strong><span>MP4, WebM, or browser supported video</span></button><input ref="fileInput" class="visually-hidden" type="file" accept="video/*" @change="loadFile" /><div class="editor-divider" /><div class="editor-assets-title"><span>In this project</span><span>1 asset</span></div><button class="editor-media-card" type="button" @click="useSample"><div class="editor-media-thumbnail"><video src="/demo-flower.mp4" preload="metadata" muted /><Play :size="13" fill="currentColor" /></div><div><strong>Flower study</strong><span>Sample video · 00:05</span></div></button><div class="editor-tip"><Sparkles :size="15" /><span>Tip: upload your own video to start editing your footage.</span></div></template>
        <template v-else-if="panel === 'Text'"><div class="editor-panel-heading"><h2>Text</h2></div><p class="editor-panel-description">Add words that stay with the moment.</p><UiButton type="button" class="editor-add-text" @click="addCaption"><Plus :size="15" /> Add text</UiButton><div class="editor-divider" /><div class="editor-assets-title"><span>Text layers</span><span>{{ captions.length }}</span></div><button v-for="caption in captions" :key="caption.id" class="editor-text-layer" type="button" :class="{ selected: selectedCaptionId === caption.id }" @click="selectedCaptionId = caption.id; seek(caption.start)"><Type :size="16" /><span>{{ caption.text || 'Untitled text' }}</span><small>{{ formatTime(caption.start) }}</small></button><p v-if="!captions.length" class="editor-empty-help">No text yet. Place the playhead and add a text layer.</p></template>
        <template v-else><div class="editor-panel-heading"><h2>Audio</h2></div><p class="editor-panel-description">Control the sound from your source video.</p><div class="editor-audio-card"><div class="audio-card-icon"><Music2 :size="20" /></div><div><strong>Original audio</strong><span>Linked to your video</span></div></div><label class="editor-field-label" for="audio-volume">Volume <span>{{ muted ? 0 : volume }}%</span></label><div class="audio-slider"><button class="editor-icon" type="button" :aria-label="muted ? 'Unmute' : 'Mute'" @click="toggleMute"><VolumeX v-if="muted" :size="17" /><Volume2 v-else :size="17" /></button><input id="audio-volume" :value="volume" type="range" min="0" max="100" @input="setVolume" /></div><p class="editor-empty-help">Audio is included in exports when the source video has a sound track.</p></template>
      </aside>

      <section class="editor-stage" aria-label="Video preview"><div class="stage-top"><span><span class="stage-live-dot" /> Preview</span><div class="ratio-control"><span>Canvas</span><select v-model="ratio" aria-label="Aspect ratio"><option value="16:9">16:9 Landscape</option><option value="9:16">9:16 Portrait</option><option value="1:1">1:1 Square</option><option value="4:5">4:5 Social</option></select></div></div><div class="stage-center"><div class="preview-frame" :style="frameStyle"><video ref="video" :src="videoSrc" :poster="projectImage" playsinline preload="auto" @loadedmetadata="onLoaded" @error="notify('This video format cannot be opened in your browser.')" @timeupdate="onTimeUpdate" @ended="onEnded" @click="togglePlay" /><img v-if="activeOverlay?.kind === 'image'" class="preview-overlay" :class="`pos-${activeOverlay.position}`" :src="activeOverlay.url" :alt="activeOverlay.label" /><div v-if="activeCaption" class="preview-caption" :class="activeCaption.position" :style="{ color: activeCaption.color, fontSize: `${Math.max(13, activeCaption.size * .55)}px` }">{{ activeCaption.text }}</div><div v-if="!isPlaying" class="preview-play" aria-hidden="true"><Play :size="22" fill="currentColor" /></div></div></div><div class="stage-controls"><button class="editor-icon" type="button" aria-label="Go to start" @click="pause(); seek(0)"><SkipBack :size="17" /></button><button class="play-control" type="button" :aria-label="isPlaying ? 'Pause' : 'Play'" @click="togglePlay"><Pause v-if="isPlaying" :size="17" fill="currentColor" /><Play v-else :size="17" fill="currentColor" /></button><button class="editor-icon" type="button" aria-label="Go to end" @click="pause(); seek(total)"><SkipForward :size="17" /></button><span class="stage-time">{{ formatTime(playhead) }} <span>/ {{ formatTime(total) }}</span></span></div></section>

      <div class="editor-right"><div class="editor-right-tabs"><button type="button" :class="{ active: rightTab === 'agent' }" @click="rightTab = 'agent'"><Sparkles :size="14" /> AI agent</button><button type="button" :class="{ active: rightTab === 'inspector' }" @click="rightTab = 'inspector'"><Settings2 :size="14" /> Inspector</button></div><AiAgentPanel v-if="rightTab === 'agent'" :video-file="sourceFile" :source-duration="sourceDuration" :source-name="sourceName" @apply="applyAgentEdit" @settings="emit('settings')" /><aside v-else class="editor-inspector"><div class="editor-panel-heading"><h2>{{ selectedCaption && panel === 'Text' ? 'Edit text' : 'Video settings' }}</h2><Settings2 :size="15" class="editor-muted" /></div><template v-if="selectedCaption && panel === 'Text'"><label class="editor-field-label" for="caption-text">Text</label><textarea id="caption-text" v-model="selectedCaption.text" rows="3" maxlength="160" /><div class="editor-field-row"><label class="editor-field-label" for="caption-start">Start (s)<input id="caption-start" type="number" min="0" :max="selectedCaption.end - .1" step=".1" :value="selectedCaption.start.toFixed(1)" @change="updateCaption('start', $event)" /></label><label class="editor-field-label" for="caption-end">End (s)<input id="caption-end" type="number" :min="selectedCaption.start + .1" :max="total" step=".1" :value="selectedCaption.end.toFixed(1)" @change="updateCaption('end', $event)" /></label></div><label class="editor-field-label" for="caption-size">Text size <span>{{ selectedCaption.size }}px</span></label><input id="caption-size" v-model.number="selectedCaption.size" class="editor-range" type="range" min="20" max="80" /><label class="editor-field-label" for="caption-color">Color</label><input id="caption-color" v-model="selectedCaption.color" class="editor-color" type="color" /><label class="editor-field-label" for="caption-position">Placement</label><select id="caption-position" v-model="selectedCaption.position" class="editor-select"><option value="bottom">Lower third</option><option value="center">Center</option></select><button class="inspector-delete" type="button" @click="removeCaption"><Trash2 :size="14" /> Delete text</button></template><template v-else><p class="editor-panel-description">Fine tune the selected clip.</p><div class="inspector-preview"><span class="inspector-preview-icon"><Film :size="18" /></span><div><strong>{{ sourceName }}</strong><span>{{ formatTime(sourceDuration) }} · Video</span></div></div><div class="editor-divider" /><div class="inspector-section-title">Trim selected clip</div><div v-if="selected" class="editor-field-row"><label class="editor-field-label" for="trim-start">In point (s)<input id="trim-start" type="number" min="0" :max="selected.end - .1" step=".1" :value="selected.start.toFixed(1)" @change="editTrim('start', $event)" /></label><label class="editor-field-label" for="trim-end">Out point (s)<input id="trim-end" type="number" :min="selected.start + .1" :max="sourceDuration" step=".1" :value="selected.end.toFixed(1)" @change="editTrim('end', $event)" /></label></div><p v-else class="editor-empty-help">Select a clip on the timeline to adjust its edges.</p><div class="editor-divider" /><div class="inspector-section-title">Canvas format</div><div class="ratio-grid"><button v-for="option in ['16:9', '9:16', '1:1', '4:5'] as Ratio[]" :key="option" type="button" :class="{ selected: ratio === option }" @click="ratio = option"><span class="ratio-shape" :class="`ratio-${option.replace(':', '-')}`" />{{ option }}</button></div><p class="editor-empty-help">The preview and export use this aspect ratio. Video fills the canvas and may be cropped.</p></template></aside></div>
    </div>

    <section class="editor-timeline" aria-label="Editing timeline"><div class="timeline-toolbar"><div class="timeline-tools"><button type="button" :disabled="!canUndo" @click="undoEdit"><Undo2 :size="15" /> Undo</button><button type="button" :disabled="!canRedo" @click="redoEdit"><Redo2 :size="15" /> Redo</button><span class="timeline-tool-divider" /><button type="button" :disabled="!segments.length" @click="editSplit"><Scissors :size="15" /> Split</button><button type="button" :disabled="!selected" @click="editDelete"><Trash2 :size="15" /> Delete</button><span class="timeline-tool-divider" /><button type="button" :disabled="!selected" aria-label="Move clip left" @click="editMove(-1)"><ArrowLeft :size="15" /></button><button type="button" :disabled="!selected" aria-label="Move clip right" @click="editMove(1)"><ArrowRight :size="15" /></button></div><div class="timeline-toolbar-right"><span>{{ segments.length }} {{ segments.length === 1 ? 'clip' : 'clips' }} · {{ formatTime(total) }}</span><span class="timeline-scale">Fit timeline <Maximize2 :size="13" /></span></div></div><div class="timeline-main"><div class="track-labels"><div class="track-header">TRACKS</div><div class="track-label"><Film :size="14" /> Video</div><div class="track-label"><Type :size="14" /> Text</div><div class="track-label"><Image :size="14" /> Overlay</div><div class="track-label"><Music2 :size="14" /> Audio</div></div><div class="track-content"><div class="ruler" @click="clickTimeline"><span v-for="tick in 9" :key="tick" :style="{ left: `${(tick - 1) * 12.5}%` }">{{ formatTime((tick - 1) / 8 * total) }}</span></div><div class="track-playhead" :style="{ left: `${timelinePercent}%` }" aria-hidden="true"><span /></div><div class="video-track" @click.self="clickTimeline"><button v-for="(segment, index) in segments" :key="segment.id" class="timeline-segment" :class="{ selected: selectedId === segment.id }" type="button" :style="{ width: `${(segment.end - segment.start) / total * 100}%` }" @click="selectedId = segment.id; seek(duration(segments.slice(0, index)))"><span class="segment-grip" /><span class="segment-filmstrip"><span v-for="frame in 5" :key="frame" :style="{ backgroundImage: `url(${projectImage || 'https://images.unsplash.com/photo-1490750967868-88aa4486c946?w=300&q=70'})` }" /></span><span class="segment-name">{{ sourceName }}</span><span class="segment-grip" /></button></div><div class="text-track" @click.self="clickTimeline"><button v-for="caption in captions" :key="caption.id" class="timeline-caption" type="button" :style="{ left: `${caption.start / total * 100}%`, width: `${(caption.end - caption.start) / total * 100}%` }" @click="panel = 'Text'; selectedCaptionId = caption.id; seek(caption.start)"><Type :size="12" /> {{ caption.text }}</button></div><div class="overlay-track" @click.self="clickTimeline"><button v-for="overlay in overlays" :key="overlay.id" class="timeline-overlay" type="button" :style="{ left: `${overlay.start / total * 100}%`, width: `${(overlay.end - overlay.start) / total * 100}%` }" @click="seek(overlay.start)"><Image :size="12" /> {{ overlay.label }}</button></div><div class="audio-track" @click="clickTimeline"><span v-if="segments.length" class="audio-waveform">{{ '▂▅▃▆▄▇▃▅▂▆▄▂▇▃▅▆▄▂▅▃▇▄▆▂▅▃▆▄▇▃▅▂▆▄▂▇▃▅▆▄▂▅▃▇▄▆▂▅▃▆▄▇▃▅▂▆▄▂▇▃▅▆▄▂▅▃▇▄▆▂' }}</span></div></div></div><div class="timeline-footer"><span>Drag the playhead to scrub · Select a clip to trim · Split to make a cut</span><span>Local edits are kept in this tab</span></div></section>

    <div v-if="exporting" class="editor-export-backdrop"><div class="export-dialog" role="dialog" aria-modal="true" aria-label="Exporting video"><div class="export-icon"><ArrowDownToLine :size="24" /></div><h2>Exporting your video</h2><p>Rendering your edits in real time. Keep this tab open.</p><div class="export-progress"><span :style="{ width: `${exportProgress}%` }" /></div><strong>{{ Math.floor(exportProgress) }}%</strong><button type="button" @click="cancelExport">Cancel export</button></div></div>
    <div v-if="renderDialogOpen && renderJob" class="editor-export-backdrop" @click.self="closeRenderDialog"><div class="export-dialog" role="dialog" aria-modal="true" aria-label="Server export"><div class="export-icon"><ArrowDownToLine :size="24" /></div><template v-if="renderResult && renderStale"><h2>Render is out of date</h2><p>This render is from an earlier version of your edit.</p><div class="export-actions"><button class="export-primary" type="button" @click="renderAgain">Render again</button><a class="export-secondary" :href="renderResult.outputUrl" :download="`${projectName || 'clipcraft-edit'}.mp4`">Download earlier MP4</a><button type="button" @click="closeRenderDialog">Close</button></div></template><template v-else-if="renderResult"><h2>Your video is ready</h2><p>Rendered on the server as an MP4.</p><p v-if="renderResult.overlaysSkipped" class="export-warning">Image overlays aren't in server exports yet — use Browser export to include them.</p><div class="export-actions"><a class="export-download" :href="renderResult.outputUrl" :download="`${projectName || 'clipcraft-edit'}.mp4`">Download MP4</a><button v-if="renderResult.overlaysSkipped" type="button" @click="switchToBrowserExport">Browser export</button><button type="button" @click="renderAgain">Render again</button><button type="button" @click="closeRenderDialog">Close</button></div></template><template v-else-if="renderJob.status === 'failed'"><h2>Server export failed</h2><p>{{ renderJob.error || 'The server could not render this video.' }}</p><div class="export-actions"><button type="button" @click="switchToBrowserExport">Try browser export</button><button type="button" @click="closeRenderDialog">Close</button></div></template><template v-else><h2>Exporting your video</h2><p>Rendering on server — you can keep editing or close this dialog</p><div class="export-progress"><span :style="{ width: `${renderJob.progress}%` }" /></div><strong>{{ Math.floor(renderJob.progress) }}%</strong><button type="button" @click="closeRenderDialog">Close</button></template></div></div>
    <div v-if="toast" class="editor-toast" role="status">{{ toast }}</div>
  </div>
</template>

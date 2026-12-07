import { formatDuration, projectStatusLabel, type ServerProject } from './api'
import { getYouTubeVideoId, type Project, type ProjectStatus } from './projects'
import type { AgentOverlay, OverlayPosition } from './agentPlan'
import type { Segment } from './timeline'

type EditorCaption = {
  id: string
  text: string
  start: number
  end: number
  color: string
  size: number
  position: 'center' | 'bottom'
}

type Ratio = '16:9' | '9:16' | '1:1' | '4:5'

const fallbackImage =
  'https://images.unsplash.com/photo-1490750967868-88aa4486c946?w=900&q=85'
const ratioSet = new Set<Ratio>(['16:9', '9:16', '1:1', '4:5'])

function asRatio(value: unknown): Ratio {
  return typeof value === 'string' && ratioSet.has(value as Ratio) ? (value as Ratio) : '16:9'
}

const overlayPositions: readonly OverlayPosition[] = ['center', 'top-left', 'top-right', 'bottom-left', 'bottom-right']

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null
}

function asOverlayPosition(value: unknown): OverlayPosition {
  return overlayPositions.find((position) => position === value) ?? 'center'
}

function formatProjectDate(value: string | null | undefined) {
  if (!value) return 'Just now'
  const timestamp = Date.parse(value)
  if (Number.isNaN(timestamp)) return 'Recently'
  const diff = Date.now() - timestamp
  if (diff < 60_000) return 'Just now'
  if (diff < 3_600_000) return `${Math.max(1, Math.floor(diff / 60_000))} min ago`
  if (diff < 86_400_000) return `${Math.max(1, Math.floor(diff / 3_600_000))} hours ago`
  if (diff < 604_800_000) return `${Math.max(1, Math.floor(diff / 86_400_000))} days ago`
  return new Date(timestamp).toLocaleDateString()
}

export function mapServerProject(server: ServerProject): Project {
  const youtubeId = server.sourceUrl ? getYouTubeVideoId(server.sourceUrl) : null
  const status: ProjectStatus = projectStatusLabel(server.status)
  const source =
    server.sourceType === 'youtube'
      ? 'YouTube'
      : server.sourceType === 'upload'
        ? 'Upload'
        : server.sourceType
  return {
    id: server.id,
    title: server.title,
    source,
    date: formatProjectDate(server.updatedAt ?? server.createdAt),
    duration: server.durationSec > 0 ? formatDuration(server.durationSec) : '—',
    clips: server.clips?.length ?? 0,
    status,
    image:
      server.posterUrl
      || (youtubeId ? `https://i.ytimg.com/vi/${youtubeId}/hqdefault.jpg` : fallbackImage),
    category: 'Project',
  }
}

export type EditorPersistState = {
  title: string
  segments: Segment[]
  captions: EditorCaption[]
  overlays: AgentOverlay[]
  ratio: Ratio
  volume: number
  muted: boolean
}

export function parseEditorTimeline(project: ServerProject) {
  const raw = project.timeline as Record<string, unknown>
  const segments = Array.isArray(raw.segments)
    ? (raw.segments as Segment[]).map((segment) => ({
        id: String(segment.id || crypto.randomUUID()),
        start: Number(segment.start) || 0,
        end: Number(segment.end) || 0,
      })).filter((segment) => segment.end > segment.start)
    : []

  const captions = Array.isArray(raw.captions)
    ? raw.captions.filter(isRecord).map((caption): EditorCaption => ({
        id: String(caption.id || crypto.randomUUID()),
        text: String(caption.text || ''),
        start: Number(caption.start) || 0,
        end: Number(caption.end) || 0,
        color: String(caption.color || '#ffffff'),
        size: Number(caption.size) || 36,
        position: caption.position === 'center' ? 'center' : 'bottom',
      })).filter((caption) => caption.end > caption.start)
    : []

  const overlays = Array.isArray(raw.overlays)
    ? raw.overlays.filter(isRecord).flatMap((overlay): AgentOverlay[] => {
        // Unknown kinds can't be previewed or exported, so drop them instead of guessing.
        if (overlay.kind !== 'image' && overlay.kind !== 'video') return []
        const parsed: AgentOverlay = {
          id: String(overlay.id || crypto.randomUUID()),
          kind: overlay.kind,
          label: String(overlay.label || 'Overlay'),
          url: String(overlay.url || ''),
          start: Number(overlay.start) || 0,
          end: Number(overlay.end) || 0,
          position: asOverlayPosition(overlay.position),
        }
        if (typeof overlay.attribution === 'string') parsed.attribution = overlay.attribution
        return parsed.url && parsed.end > parsed.start ? [parsed] : []
      })
    : []

  const audio = (raw.audio ?? {}) as Record<string, unknown>
  const volume = Number.isFinite(Number(audio.volume)) ? Number(audio.volume) : 85
  const muted = Boolean(audio.muted)

  return {
    title: project.title,
    mediaUrl: project.mediaUrl || '',
    posterUrl: project.posterUrl || '',
    durationSec: project.durationSec,
    ratio: asRatio(raw.aspectRatio ?? project.aspectRatio),
    segments,
    captions,
    overlays,
    volume,
    muted,
  }
}

export function toSavePayload(state: EditorPersistState) {
  const durationSec = state.segments.reduce((sum, segment) => sum + (segment.end - segment.start), 0)
  return {
    title: state.title.trim() || 'Untitled project',
    aspectRatio: state.ratio,
    durationSec,
    timeline: {
      segments: state.segments,
      captions: state.captions,
      overlays: state.overlays,
      aspectRatio: state.ratio,
      audio: { volume: state.volume, muted: state.muted },
    },
  }
}

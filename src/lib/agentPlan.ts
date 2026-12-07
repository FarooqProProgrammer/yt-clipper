import { normalizeStoryboard, storyboardEdits, type Ratio, type Storyboard } from './storyboard'

export type OverlayPosition = 'center' | 'top-left' | 'top-right' | 'bottom-left' | 'bottom-right'
export type AgentOverlay = {
  id: string
  kind: 'image' | 'video'
  label: string
  url: string
  start: number
  end: number
  position: OverlayPosition
  attribution?: string
}

export type AgentPlan = Storyboard & {
  volume: number
  muted: boolean
  overlays: AgentOverlay[]
}

export type AppliedAgentEdit = {
  segments: Array<{ id: string; start: number; end: number }>
  captions: Array<{ text: string; start: number; end: number }>
  overlays: AgentOverlay[]
  ratio: Ratio
  volume: number
  muted: boolean
}

const positions: OverlayPosition[] = ['center', 'top-left', 'top-right', 'bottom-left', 'bottom-right']

function clampVolume(value: unknown): number {
  if (typeof value !== 'number' || !Number.isFinite(value)) return 100
  return Math.max(0, Math.min(100, Math.round(value)))
}

function mapOverlayToOutput(
  overlay: Record<string, unknown>,
  index: number,
  beats: Storyboard['beats'],
): AgentOverlay {
  const start = typeof overlay.start === 'number' && Number.isFinite(overlay.start) ? overlay.start : NaN
  const end = typeof overlay.end === 'number' && Number.isFinite(overlay.end) ? overlay.end : NaN
  if (!Number.isFinite(start) || !Number.isFinite(end) || end - start < 0.05) {
    throw new Error('Invalid overlay timing')
  }

  const kind = overlay.kind === 'video' ? 'video' : 'image'
  const label = typeof overlay.label === 'string' && overlay.label.trim() ? overlay.label.trim().slice(0, 80) : `Overlay ${index + 1}`
  const url = typeof overlay.url === 'string' ? overlay.url.trim() : ''
  if (!url) throw new Error('Overlay url is required')
  const position = positions.includes(overlay.position as OverlayPosition)
    ? overlay.position as OverlayPosition
    : 'center'
  const attribution = typeof overlay.attribution === 'string' ? overlay.attribution.slice(0, 240) : undefined

  let outputStart: number | null = null
  let outputEnd: number | null = null
  let cursor = 0

  for (const beat of beats) {
    const length = beat.end - beat.start
    const overlapStart = Math.max(beat.start, start)
    const overlapEnd = Math.min(beat.end, end)
    if (overlapEnd - overlapStart >= 0.05) {
      const mappedStart = cursor + (overlapStart - beat.start)
      const mappedEnd = cursor + (overlapEnd - beat.start)
      if (outputStart === null) outputStart = mappedStart
      outputEnd = mappedEnd
    }
    cursor += length
  }

  if (outputStart === null || outputEnd === null || outputEnd - outputStart < 0.05) {
    throw new Error('Overlay sits outside the edited timeline')
  }

  return {
    id: typeof overlay.id === 'string' && overlay.id ? overlay.id : `overlay-${index + 1}`,
    kind,
    label,
    url,
    start: outputStart,
    end: outputEnd,
    position,
    ...(attribution ? { attribution } : {}),
  }
}

export function normalizeAgentPlan(value: unknown, sourceDuration: number): AgentPlan {
  const storyboard = normalizeStoryboard(value, sourceDuration)
  if (!value || typeof value !== 'object') throw new Error('Invalid agent plan')
  const raw = value as Record<string, unknown>
  const volume = clampVolume(raw.volume)
  const muted = Boolean(raw.muted)
  const rawOverlays = Array.isArray(raw.overlays) ? raw.overlays : []
  const overlays = rawOverlays.slice(0, 12).map((item, index) => {
    if (!item || typeof item !== 'object') throw new Error('Invalid overlay')
    return mapOverlayToOutput(item as Record<string, unknown>, index, storyboard.beats)
  })

  return {
    ...storyboard,
    volume,
    muted,
    overlays,
  }
}

export function applyAgentPlan(plan: AgentPlan): AppliedAgentEdit {
  const edits = storyboardEdits(plan)
  return {
    segments: edits.segments,
    captions: edits.captions,
    overlays: plan.overlays.map((overlay) => ({ ...overlay })),
    ratio: plan.aspectRatio,
    volume: plan.volume,
    muted: plan.muted,
  }
}

export { normalizeStoryboard, storyboardEdits, positions }

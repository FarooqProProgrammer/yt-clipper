export type Segment = { id: string; start: number; end: number }
export type Edge = 'start' | 'end'
const minimumLength = 0.1

export function duration(segments: Segment[]): number {
  return segments.reduce((total, segment) => total + segment.end - segment.start, 0)
}

export function locateTime(segments: Segment[], time: number): { index: number; sourceTime: number } | null {
  if (!segments.length) return null
  let elapsed = 0
  const position = Math.max(0, Math.min(time, duration(segments)))
  for (let index = 0; index < segments.length; index++) {
    const segment = segments[index]!
    const length = segment.end - segment.start
    if (position < elapsed + length || index === segments.length - 1) {
      return { index, sourceTime: segment.start + Math.min(position - elapsed, length) }
    }
    elapsed += length
  }
  return null
}

export function splitAt(segments: Segment[], time: number, newId: string): Segment[] {
  const position = locateTime(segments, time)
  if (!position) return segments
  const segment = segments[position.index]!
  if (position.sourceTime - segment.start < minimumLength || segment.end - position.sourceTime < minimumLength) return segments
  return [
    ...segments.slice(0, position.index),
    { ...segment, end: position.sourceTime },
    { ...segment, id: newId, start: position.sourceTime },
    ...segments.slice(position.index + 1),
  ]
}

export function trimSegment(segments: Segment[], id: string, edge: Edge, value: number): Segment[] {
  return segments.map((segment) => {
    if (segment.id !== id) return segment
    return edge === 'start'
      ? { ...segment, start: Math.max(0, Math.min(value, segment.end - minimumLength)) }
      : { ...segment, end: Math.max(segment.start + minimumLength, Math.min(value, segment.end)) }
  })
}

export function removeSegment(segments: Segment[], id: string): Segment[] {
  return segments.filter((segment) => segment.id !== id)
}

function stableStringify(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map(stableStringify).join(',')}]`
  if (value && typeof value === 'object') {
    const entries = Object.entries(value).filter(([, entry]) => entry !== undefined).sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0))
    return `{${entries.map(([key, entry]) => `${JSON.stringify(key)}:${stableStringify(entry)}`).join(',')}}`
  }
  return JSON.stringify(value) ?? 'null'
}

/** Identifies the rendered content of a saved timeline (segments, captions, overlays, ratio, audio); key order doesn't matter. */
export function timelineFingerprint(timeline: Record<string, unknown>): string {
  return stableStringify(timeline)
}

export function moveSegment(segments: Segment[], id: string, direction: -1 | 1): Segment[] {
  const index = segments.findIndex((segment) => segment.id === id)
  const target = index + direction
  if (index < 0 || target < 0 || target >= segments.length) return segments
  const next = [...segments]
  ;[next[index], next[target]] = [next[target]!, next[index]!]
  return next
}

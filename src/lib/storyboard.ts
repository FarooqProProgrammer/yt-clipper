import type { Segment } from './timeline'

export type Ratio = '16:9' | '9:16' | '1:1' | '4:5'
export type StoryBeat = { id: string; title: string; purpose: string; start: number; end: number; caption: string }
// `warnings` comes from the server, e.g. 'no_transcript' when the storyboard was built from frames only.
export type Storyboard = { summary: string; aspectRatio: Ratio; beats: StoryBeat[]; warnings?: string[] }
export type StoryboardEdits = { segments: Segment[]; captions: { text: string; start: number; end: number }[] }

const ratios: Ratio[] = ['16:9', '9:16', '1:1', '4:5']

export function normalizeStoryboard(value: unknown, sourceDuration: number): Storyboard {
  if (!value || typeof value !== 'object' || !Number.isFinite(sourceDuration) || sourceDuration <= 0) throw new Error('Invalid storyboard')
  const raw = value as Record<string, unknown>
  const beats = Array.isArray(raw.beats) ? raw.beats : []
  const validBeats: StoryBeat[] = beats.slice(0, 12).flatMap((item, index) => {
    if (!item || typeof item !== 'object') return []
    const beat = item as Record<string, unknown>
    if (typeof beat.start !== 'number' || typeof beat.end !== 'number' || !Number.isFinite(beat.start) || !Number.isFinite(beat.end)) return []
    const start = Math.max(0, Math.min(sourceDuration, beat.start))
    const end = Math.max(0, Math.min(sourceDuration, beat.end))
    if (end - start < .1) return []
    return [{
      id: typeof beat.id === 'string' && beat.id ? beat.id : `beat-${index + 1}`,
      title: typeof beat.title === 'string' ? beat.title.slice(0, 80) : `Scene ${index + 1}`,
      purpose: typeof beat.purpose === 'string' ? beat.purpose.slice(0, 240) : '',
      start, end,
      caption: typeof beat.caption === 'string' ? beat.caption.slice(0, 160) : '',
    }]
  })
  if (!validBeats.length) throw new Error('No usable scenes were found in the storyboard')
  const warnings = Array.isArray(raw.warnings) ? raw.warnings.filter((item): item is string => typeof item === 'string') : []
  return {
    summary: typeof raw.summary === 'string' ? raw.summary.slice(0, 400) : 'Video edit plan',
    aspectRatio: ratios.includes(raw.aspectRatio as Ratio) ? raw.aspectRatio as Ratio : '16:9',
    beats: validBeats,
    ...(warnings.length ? { warnings } : {}),
  }
}

export function storyboardEdits(storyboard: Storyboard): StoryboardEdits {
  let offset = 0
  const captions: StoryboardEdits['captions'] = []
  const segments = storyboard.beats.map((beat) => {
    const length = beat.end - beat.start
    if (beat.caption.trim()) captions.push({ text: beat.caption.trim(), start: offset, end: offset + length })
    offset += length
    return { id: beat.id, start: beat.start, end: beat.end }
  })
  return { segments, captions }
}

export function draftStoryboard(prompt: string, sourceDuration: number): Storyboard {
  if (!Number.isFinite(sourceDuration) || sourceDuration <= 0) throw new Error('Load a video before planning an edit')
  const hookEnd = sourceDuration * .22
  const buildEnd = sourceDuration * .76
  const portrait = /shorts?|reels?|tiktok|vertical|portrait|9:16/i.test(prompt)
  const beats: StoryBeat[] = [
    { id: 'hook', title: 'Opening', purpose: 'Establish the subject and draw attention.', start: 0, end: hookEnd, caption: '' },
    { id: 'story', title: 'The story', purpose: 'Let the main idea develop.', start: hookEnd, end: buildEnd, caption: '' },
    { id: 'close', title: 'Closing moment', purpose: 'End on a clear visual beat.', start: buildEnd, end: sourceDuration, caption: '' },
  ]
  return { summary: `Local timing draft for “${prompt.trim().slice(0, 100)}”. Connect the AI service for a content-aware storyboard.`, aspectRatio: portrait ? '9:16' : '16:9', beats }
}

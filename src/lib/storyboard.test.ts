import { describe, expect, it } from 'vitest'
import { draftStoryboard, normalizeStoryboard, storyboardEdits } from './storyboard'

describe('storyboard planning', () => {
  it('rejects invalid beats and clamps valid source ranges to media duration', () => {
    const plan = normalizeStoryboard({ summary: 'Short story', aspectRatio: '9:16', beats: [
      { id: 'a', title: 'Hook', purpose: 'Open', start: -2, end: 3, caption: 'Watch this' },
      { id: 'b', title: 'Bad', purpose: '', start: 9, end: 8, caption: '' },
      { id: 'c', title: 'Close', purpose: 'End', start: 8, end: 15, caption: '' },
    ] }, 10)
    expect(plan.aspectRatio).toBe('9:16')
    expect(plan.beats.map((beat) => [beat.start, beat.end])).toEqual([[0, 3], [8, 10]])
  })

  it('keeps server warnings such as a missing transcript', () => {
    const beats = [{ id: 'a', title: 'Hook', purpose: 'Open', start: 0, end: 3, caption: '' }]
    const warned = normalizeStoryboard({ summary: 'S', aspectRatio: '9:16', beats, warnings: ['no_transcript', 7] }, 10)
    expect(warned.warnings).toEqual(['no_transcript'])
    expect(normalizeStoryboard({ summary: 'S', aspectRatio: '9:16', beats }, 10).warnings).toBeUndefined()
    expect(normalizeStoryboard({ summary: 'S', aspectRatio: '9:16', beats, warnings: 'nope' }, 10).warnings).toBeUndefined()
  })

  it('maps source cuts into consecutive output captions', () => {
    const edits = storyboardEdits({ summary: 'Cut', aspectRatio: '16:9', beats: [
      { id: 'one', title: 'Hook', purpose: '', start: 2, end: 4, caption: 'Hello' },
      { id: 'two', title: 'End', purpose: '', start: 8, end: 11, caption: 'Bye' },
    ] })
    expect(edits.segments).toEqual([{ id: 'one', start: 2, end: 4 }, { id: 'two', start: 8, end: 11 }])
    expect(edits.captions).toEqual([{ text: 'Hello', start: 0, end: 2 }, { text: 'Bye', start: 2, end: 5 }])
  })

  it('creates a usable local timing draft for a short video', () => {
    const plan = draftStoryboard('Make a punchy teaser', 5)
    expect(plan.beats.length).toBe(3)
    expect(plan.beats[0]!.start).toBe(0)
    expect(plan.beats.at(-1)!.end).toBe(5)
    expect(plan.summary).toContain('timing draft')
  })
})

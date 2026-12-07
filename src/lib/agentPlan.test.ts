import { describe, expect, it } from 'vitest'
import { applyAgentPlan, normalizeAgentPlan } from './agentPlan'

describe('agent edit plan', () => {
  it('builds complete editor state from source cuts, captions, and overlays', () => {
    const plan = normalizeAgentPlan({
      summary: 'Teaser',
      aspectRatio: '9:16',
      volume: 70,
      muted: false,
      beats: [
        { id: 'a', title: 'Hook', purpose: 'Open', start: 0, end: 2, caption: 'Start here' },
        { id: 'b', title: 'End', purpose: 'Close', start: 4, end: 6, caption: 'Done' },
      ],
      overlays: [
        { id: 'o1', kind: 'image', label: 'Sky', url: 'https://upload.wikimedia.org/wikipedia/commons/3/3f/Fronalpstock_big.jpg', start: 0.5, end: 2.5, position: 'top-right' },
      ],
    }, 8)

    const result = applyAgentPlan(plan)
    expect(result.ratio).toBe('9:16')
    expect(result.volume).toBe(70)
    expect(result.segments).toEqual([
      { id: 'a', start: 0, end: 2 },
      { id: 'b', start: 4, end: 6 },
    ])
    expect(result.captions.map((caption) => [caption.text, caption.start, caption.end])).toEqual([
      ['Start here', 0, 2],
      ['Done', 2, 4],
    ])
    expect(result.overlays[0]).toMatchObject({ label: 'Sky', start: 0.5, end: 2, position: 'top-right' })
  })

  it('carries the no-transcript warning through to the agent plan', () => {
    const plan = normalizeAgentPlan({
      summary: 'Frames only', aspectRatio: '16:9', warnings: ['no_transcript'],
      beats: [{ id: 'a', title: 'A', purpose: 'p', start: 0, end: 2, caption: '' }],
    }, 10)
    expect(plan.warnings).toEqual(['no_transcript'])
  })

  it('rejects overlays that sit outside the resulting output timeline', () => {
    expect(() => normalizeAgentPlan({
      summary: 'Bad overlay',
      aspectRatio: '16:9',
      beats: [{ id: 'a', title: 'Only', purpose: 'x', start: 0, end: 2, caption: '' }],
      overlays: [{ id: 'o1', kind: 'image', label: 'Late', url: 'https://example.com/a.jpg', start: 3, end: 4, position: 'center' }],
    }, 5)).toThrow(/overlay/i)
  })
})

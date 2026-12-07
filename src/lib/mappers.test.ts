import { describe, expect, it } from 'vitest'
import { mapServerProject, toSavePayload } from './mappers'

describe('project mappers', () => {
  it('maps a server project to a dashboard card', () => {
    const card = mapServerProject({
      id: 'prj_1',
      title: 'Podcast highlight',
      sourceType: 'youtube',
      sourceUrl: 'https://youtu.be/dQw4w9WgXcQ',
      mediaUrl: '/media/prj_1/source.mp4',
      posterUrl: null,
      durationSec: 125,
      status: 'ready',
      aspectRatio: '9:16',
      timeline: { segments: [], captions: [] },
      clips: [{ id: 'a', title: 'Hook', start: 0, end: 5 }],
    })
    expect(card).toMatchObject({
      id: 'prj_1',
      source: 'YouTube',
      duration: '02:05',
      clips: 1,
      status: 'Ready',
      category: 'Project',
    })
    expect(card.image).toBe('https://i.ytimg.com/vi/dQw4w9WgXcQ/hqdefault.jpg')
  })

  it('builds a save payload that persists the full editor state', () => {
    const payload = toSavePayload({
      title: 'Edit',
      segments: [{ id: 'a', start: 0, end: 2 }],
      captions: [{ id: 'c', text: 'Hi', start: 0, end: 1, color: '#fff', size: 40, position: 'bottom' }],
      overlays: [{ id: 'o', kind: 'image', label: 'Sky', url: 'https://x/a.jpg', start: 0, end: 1, position: 'top-right' }],
      ratio: '9:16',
      volume: 70,
      muted: true,
    })
    expect(payload.aspectRatio).toBe('9:16')
    expect(payload.timeline.overlays).toHaveLength(1)
    expect(payload.timeline.audio).toEqual({ volume: 70, muted: true })
  })
})

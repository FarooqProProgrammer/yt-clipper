import { describe, expect, it } from 'vitest'
import type { ServerProject } from './api'
import { mapServerProject, parseEditorTimeline, toSavePayload } from './mappers'

const serverProject: ServerProject = {
  id: 'prj_1', title: 'Edit', sourceType: 'upload', durationSec: 10, status: 'ready', aspectRatio: '16:9',
  timeline: { segments: [], captions: [] }, clips: [],
}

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

  it('shows failed server projects as Failed and unknown statuses as Processing', () => {
    const base = {
      id: 'prj_2', title: 'Broken', sourceType: 'upload', durationSec: 0, aspectRatio: '16:9',
      timeline: { segments: [], captions: [] }, clips: [],
    }
    expect(mapServerProject({ ...base, status: 'failed' }).status).toBe('Failed')
    expect(mapServerProject({ ...base, status: 'queued' }).status).toBe('Processing')
  })

  it('narrows server caption positions to center or bottom', () => {
    const parsed = parseEditorTimeline({
      ...serverProject,
      timeline: {
        segments: [],
        captions: [
          { id: 'a', text: 'Top', start: 0, end: 1, color: '#fff', size: 40, position: 'top' },
          { id: 'b', text: 'Mid', start: 1, end: 2, color: '#fff', size: 40, position: 'center' },
        ],
      },
    })
    expect(parsed.captions.map((caption) => caption.position)).toEqual(['bottom', 'center'])
  })

  it('drops overlays with unknown kinds and defaults invalid positions', () => {
    const parsed = parseEditorTimeline({
      ...serverProject,
      timeline: {
        segments: [],
        captions: [],
        overlays: [
          { id: 'i', kind: 'image', label: 'Sky', url: 'https://x/a.jpg', start: 0, end: 1, position: 'diagonal', attribution: 'Pexels' },
          { id: 'v', kind: 'video', label: 'Clip', url: 'https://x/b.mp4', start: 1, end: 2, position: 'top-left' },
          { id: 'g', kind: 'gif', label: 'Gif', url: 'https://x/c.gif', start: 0, end: 1, position: 'center' },
        ],
      },
    })
    expect(parsed.overlays).toEqual([
      { id: 'i', kind: 'image', label: 'Sky', url: 'https://x/a.jpg', start: 0, end: 1, position: 'center', attribution: 'Pexels' },
      { id: 'v', kind: 'video', label: 'Clip', url: 'https://x/b.mp4', start: 1, end: 2, position: 'top-left' },
    ])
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

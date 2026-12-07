import { describe, expect, it } from 'vitest'
import { createHistory, pushHistory, redo, undo, type EditorSnapshot } from './history'

const a: EditorSnapshot = {
  segments: [{ id: '1', start: 0, end: 2 }],
  captions: [],
  overlays: [],
  ratio: '16:9',
  volume: 100,
  muted: false,
}
const b: EditorSnapshot = {
  segments: [{ id: '1', start: 0, end: 1 }, { id: '2', start: 1, end: 2 }],
  captions: [{ id: 'c', text: 'Hi', start: 0, end: 1, color: '#fff', size: 40, position: 'bottom' }],
  overlays: [{ id: 'o1', kind: 'image', label: 'Sky', url: 'https://example.com/a.jpg', start: 0, end: 1, position: 'top-right' }],
  ratio: '9:16',
  volume: 70,
  muted: true,
}

describe('editor history', () => {
  it('undoes and redoes snapshots without mutating past entries', () => {
    let history = createHistory(a)
    history = pushHistory(history, b)
    const undone = undo(history)
    expect(undone.present).toEqual(a)
    expect(undone.canRedo).toBe(true)
    const redone = redo(undone)
    expect(redone.present).toEqual(b)
    expect(redone.canUndo).toBe(true)
  })

  it('does not push duplicate consecutive snapshots', () => {
    let history = createHistory(a)
    history = pushHistory(history, a)
    expect(history.past).toHaveLength(0)
  })

  it('preserves overlays and audio settings across undo', () => {
    let history = createHistory(a)
    history = pushHistory(history, b)
    const undone = undo(history)
    expect(undone.present.overlays).toEqual([])
    expect(undone.present.volume).toBe(100)
    expect(undone.present.muted).toBe(false)
    const redone = redo(undone)
    expect(redone.present.overlays[0]?.label).toBe('Sky')
    expect(redone.present.volume).toBe(70)
    expect(redone.present.muted).toBe(true)
  })
})

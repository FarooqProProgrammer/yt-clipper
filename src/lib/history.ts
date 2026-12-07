import type { AgentOverlay } from './agentPlan'

export type EditorSnapshot = {
  segments: Array<{ id: string; start: number; end: number }>
  captions: Array<{ id: string; text: string; start: number; end: number; color: string; size: number; position: 'center' | 'bottom' }>
  overlays: AgentOverlay[]
  ratio: '16:9' | '9:16' | '1:1' | '4:5'
  volume: number
  muted: boolean
}

export type EditorHistory = {
  past: EditorSnapshot[]
  present: EditorSnapshot
  future: EditorSnapshot[]
  canUndo: boolean
  canRedo: boolean
}

function clone(snapshot: EditorSnapshot): EditorSnapshot {
  return structuredClone(snapshot)
}

function meta(past: EditorSnapshot[], present: EditorSnapshot, future: EditorSnapshot[]): EditorHistory {
  return { past, present, future, canUndo: past.length > 0, canRedo: future.length > 0 }
}

export function createHistory(present: EditorSnapshot): EditorHistory {
  return meta([], clone(present), [])
}

export function pushHistory(history: EditorHistory, next: EditorSnapshot): EditorHistory {
  if (JSON.stringify(history.present) === JSON.stringify(next)) return history
  return meta([...history.past, clone(history.present)].slice(-40), clone(next), [])
}

export function undo(history: EditorHistory): EditorHistory {
  if (!history.past.length) return history
  const past = [...history.past]
  const previous = past.pop()!
  return meta(past, previous, [clone(history.present), ...history.future])
}

export function redo(history: EditorHistory): EditorHistory {
  if (!history.future.length) return history
  const [next, ...future] = history.future
  return meta([...history.past, clone(history.present)], next!, future)
}

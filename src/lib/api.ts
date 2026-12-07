import type { ProjectStatus } from './projects'

export type ServerProject = {
  id: string
  title: string
  sourceType: string
  sourceUrl?: string | null
  mediaUrl?: string | null
  posterUrl?: string | null
  durationSec: number
  status: string
  aspectRatio: '16:9' | '9:16' | '1:1' | '4:5' | string
  timeline: {
    segments: Array<{ id: string; start: number; end: number }>
    captions: Array<Record<string, unknown>>
    overlays?: Array<Record<string, unknown>>
    audio?: { volume?: number; muted?: boolean }
    aspectRatio?: string
  }
  createdAt?: string | null
  updatedAt?: string | null
  clips: Array<{ id: string; title: string; start: number; end: number; caption?: string }>
}

export type ServerJob = {
  id: string
  projectId: string
  type: string
  status: 'queued' | 'running' | 'completed' | 'failed' | string
  progress: number
  prompt: string
  error?: string | null
  result?: Record<string, unknown> | null
  createdAt?: string | null
  updatedAt?: string | null
}

export function formatDuration(seconds: number) {
  const total = Math.max(0, Math.floor(seconds))
  const minutes = Math.floor(total / 60)
  return `${String(minutes).padStart(2, '0')}:${String(total % 60).padStart(2, '0')}`
}

export function projectStatusLabel(status: string): ProjectStatus {
  if (status === 'ready') return 'Ready'
  if (status === 'failed') return 'Failed'
  return 'Processing'
}

export async function fetchProjects(): Promise<ServerProject[]> {
  const response = await fetch('/api/projects')
  if (!response.ok) throw new Error('projects_unavailable')
  return response.json()
}

export async function fetchProject(id: string): Promise<ServerProject> {
  const response = await fetch(`/api/projects/${id}`)
  if (!response.ok) throw new Error('project_not_found')
  return response.json()
}

export async function saveProject(id: string, body: Record<string, unknown>): Promise<ServerProject> {
  const response = await fetch(`/api/projects/${id}`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  if (!response.ok) throw new Error('project_save_failed')
  return response.json()
}

export async function importYoutube(url: string, prompt: string) {
  const response = await fetch('/api/projects/import-youtube', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ url, prompt, autoStoryboard: true }),
  })
  if (!response.ok) {
    const detail = await response.json().catch(() => null)
    throw new Error(typeof detail?.detail === 'string' ? detail.detail : 'youtube_import_failed')
  }
  return response.json() as Promise<{ project: ServerProject; job: ServerJob }>
}

export async function enqueueStoryboard(projectId: string, prompt: string): Promise<ServerJob> {
  const response = await fetch(`/api/projects/${projectId}/storyboard`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ prompt }),
  })
  if (!response.ok) throw new Error('storyboard_enqueue_failed')
  return response.json()
}

/** The API could not be reached (network error or a 5xx such as the dev proxy's 502). */
export class ApiOfflineError extends Error {
  constructor(message = 'api_offline') {
    super(message)
    this.name = 'ApiOfflineError'
  }
}

export async function startRender(projectId: string): Promise<ServerJob> {
  let response: Response
  try {
    response = await fetch(`/api/projects/${projectId}/render`, { method: 'POST' })
  } catch {
    throw new ApiOfflineError()
  }
  if (!response.ok) {
    const detail = await response.json().catch(() => null)
    if (typeof detail?.detail === 'string') throw new Error(detail.detail)
    if (response.status >= 500) throw new ApiOfflineError('render_enqueue_failed')
    throw new Error('render_enqueue_failed')
  }
  return response.json()
}

export async function fetchJob(jobId: string): Promise<ServerJob> {
  const response = await fetch(`/api/jobs/${jobId}`)
  if (!response.ok) throw new Error('job_not_found')
  return response.json()
}

export async function fetchProjectJobs(projectId: string): Promise<ServerJob[]> {
  const response = await fetch(`/api/projects/${projectId}/jobs`)
  if (!response.ok) throw new Error('project_jobs_unavailable')
  return response.json()
}

/** The newest queued/running render job, so Export can re-attach to it instead of enqueuing a duplicate. */
export function findActiveRender(jobs: ServerJob[]): ServerJob | null {
  let newest: ServerJob | null = null
  let newestTime = -Infinity
  for (const job of jobs) {
    if (job.type !== 'render' || (job.status !== 'queued' && job.status !== 'running')) continue
    const parsed = job.createdAt ? Date.parse(job.createdAt) : NaN
    const time = Number.isFinite(parsed) ? parsed : -Infinity
    // Strictly newer only: ties (including missing timestamps) keep the server's newest-first order.
    if (!newest || time > newestTime) {
      newest = job
      newestTime = time
    }
  }
  return newest
}

export type AssetResult = {
  id: string
  title: string
  url: string
  thumbnail?: string
  mime: string
  kind: 'image' | 'video' | string
  license: string
  attribution?: string | null
  sourcePage?: string
}

export async function searchAssets(query: string, kind: 'image' | 'video' = 'image', limit = 6): Promise<AssetResult[]> {
  const params = new URLSearchParams({ q: query, kind, limit: String(limit) })
  const response = await fetch(`/api/assets/search?${params}`)
  if (!response.ok) throw new Error('asset_search_failed')
  return response.json()
}

export async function fetchAsset(assetId: string): Promise<AssetResult> {
  const response = await fetch(`/api/assets/${encodeURIComponent(assetId)}`)
  if (!response.ok) throw new Error('asset_not_found')
  return response.json()
}

import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiOfflineError, fetchProjectJobs, findActiveRender, formatDuration, projectStatusLabel, startRender, type ServerJob } from './api'

function job(id: string, type: string, status: string, createdAt: string | null): ServerJob {
  return { id, projectId: 'prj_1', type, status, progress: 0, prompt: '', createdAt }
}

describe('findActiveRender', () => {
  it('picks the newest queued or running render', () => {
    const jobs = [
      job('old_running', 'render', 'running', '2026-12-07T10:00:00+00:00'),
      job('new_queued', 'render', 'queued', '2026-12-07T10:05:00+00:00'),
      job('mid_running', 'render', 'running', '2026-12-07T10:02:00+00:00'),
    ]
    expect(findActiveRender(jobs)?.id).toBe('new_queued')
  })

  it('ignores other job types and finished renders', () => {
    const jobs = [
      job('story', 'storyboard', 'running', '2026-12-07T10:09:00+00:00'),
      job('done', 'render', 'completed', '2026-12-07T10:08:00+00:00'),
      job('broken', 'render', 'failed', '2026-12-07T10:07:00+00:00'),
      job('active', 'render', 'queued', '2026-12-07T10:00:00+00:00'),
    ]
    expect(findActiveRender(jobs)?.id).toBe('active')
  })

  it('returns null when nothing is in flight', () => {
    expect(findActiveRender([])).toBeNull()
    expect(findActiveRender([job('done', 'render', 'completed', null), job('imp', 'youtube_import', 'queued', null)])).toBeNull()
  })

  it('keeps server order (newest first) when timestamps are missing', () => {
    expect(findActiveRender([job('first', 'render', 'running', null), job('second', 'render', 'queued', null)])?.id).toBe('first')
  })
})

describe('fetchProjectJobs', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('gets the project job list', async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify([job('j1', 'render', 'queued', null)]), { status: 200 }))
    vi.stubGlobal('fetch', fetchMock)
    await expect(fetchProjectJobs('prj_1')).resolves.toMatchObject([{ id: 'j1' }])
    expect(fetchMock).toHaveBeenCalledWith('/api/projects/prj_1/jobs')
  })

  it('throws when the list is unavailable', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('nope', { status: 503 })))
    await expect(fetchProjectJobs('prj_1')).rejects.toThrow('project_jobs_unavailable')
  })
})

describe('api helpers', () => {
  it('formats durations for cards', () => {
    expect(formatDuration(65)).toBe('01:05')
    expect(formatDuration(0)).toBe('00:00')
  })

  it('maps server status labels for the dashboard', () => {
    expect(projectStatusLabel('processing')).toBe('Processing')
    expect(projectStatusLabel('ready')).toBe('Ready')
  })

  it('labels failed projects and treats unknown statuses as processing', () => {
    expect(projectStatusLabel('failed')).toBe('Failed')
    expect(projectStatusLabel('queued')).toBe('Processing')
  })
})

describe('startRender', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('startRender posts to the project render endpoint', async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({ id: 'job_1', status: 'queued', progress: 0 }), { status: 200 }))
    vi.stubGlobal('fetch', fetchMock)
    await expect(startRender('prj_1')).resolves.toMatchObject({ id: 'job_1' })
    expect(fetchMock).toHaveBeenCalledWith('/api/projects/prj_1/render', expect.objectContaining({ method: 'POST' }))
  })

  it('startRender surfaces server detail messages', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify({ detail: 'Project has no media to render' }), { status: 422 })))
    await expect(startRender('prj_1')).rejects.toThrow('Project has no media to render')
  })

  it('startRender falls back to a generic error when detail is not a string', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify({ detail: [{ msg: 'bad' }] }), { status: 422 })))
    const error = await startRender('prj_1').catch((cause: unknown) => cause)
    expect(error).toBeInstanceOf(Error)
    expect((error as Error).message).toBe('render_enqueue_failed')
    expect(error).not.toBeInstanceOf(ApiOfflineError)
  })

  it('startRender flags network failures as API offline', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')))
    await expect(startRender('prj_1')).rejects.toBeInstanceOf(ApiOfflineError)
  })

  it('startRender flags proxy 5xx responses as API offline', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('Bad Gateway', { status: 502 })))
    const error = await startRender('prj_1').catch((cause: unknown) => cause)
    expect(error).toBeInstanceOf(ApiOfflineError)
    expect((error as Error).message).toBe('render_enqueue_failed')
  })
})

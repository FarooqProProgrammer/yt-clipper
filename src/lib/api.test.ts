import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiOfflineError, formatDuration, projectStatusLabel, startRender } from './api'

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

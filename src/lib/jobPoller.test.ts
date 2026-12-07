import { afterEach, describe, expect, it, vi } from 'vitest'
import { pollJob } from './jobPoller'

const originalFetch = globalThis.fetch

afterEach(() => {
  globalThis.fetch = originalFetch
  vi.restoreAllMocks()
})

describe('pollJob', () => {
  it('calls back with terminal status and stops polling', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce({
        ok: true,
        json: async () => ({ id: 'job_1', projectId: 'prj_1', type: 'youtube_import', status: 'running', progress: 40, prompt: '' }),
      })
      .mockResolvedValueOnce({
        ok: true,
        json: async () => ({ id: 'job_1', projectId: 'prj_1', type: 'youtube_import', status: 'completed', progress: 100, prompt: '' }),
      })
    globalThis.fetch = fetchMock as typeof fetch

    const updates: string[] = []
    const controller = pollJob('job_1', (job) => { updates.push(job.status) }, { intervalMs: 10 })
    await vi.waitFor(() => expect(updates).toContain('completed'))
    controller.stop()
    expect(updates).toEqual(['running', 'completed'])
  })
})

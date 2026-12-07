import { fetchJob, type ServerJob } from './api'

export type PollController = { stop: () => void }

export function pollJob(
  jobId: string,
  onUpdate: (job: ServerJob) => void,
  options: { intervalMs?: number; timeoutMs?: number } = {},
): PollController {
  const intervalMs = options.intervalMs ?? 1500
  const timeoutMs = options.timeoutMs ?? 15 * 60_000
  const started = Date.now()
  let stopped = false
  let timer: ReturnType<typeof setTimeout> | undefined

  async function tick() {
    if (stopped) return
    try {
      const job = await fetchJob(jobId)
      if (stopped) return // stop() was called while the request was in flight
      onUpdate(job)
      if (['completed', 'failed'].includes(job.status)) return
      if (Date.now() - started > timeoutMs) return
      timer = setTimeout(() => { void tick() }, intervalMs)
    } catch {
      if (!stopped && Date.now() - started <= timeoutMs) {
        timer = setTimeout(() => { void tick() }, intervalMs * 2)
      }
    }
  }

  void tick()
  return {
    stop() {
      stopped = true
      if (timer) clearTimeout(timer)
    },
  }
}

import { describe, expect, it } from 'vitest'
import { formatDuration, projectStatusLabel } from './api'

describe('api helpers', () => {
  it('formats durations for cards', () => {
    expect(formatDuration(65)).toBe('01:05')
    expect(formatDuration(0)).toBe('00:00')
  })

  it('maps server status labels for the dashboard', () => {
    expect(projectStatusLabel('processing')).toBe('Processing')
    expect(projectStatusLabel('ready')).toBe('Ready')
  })
})

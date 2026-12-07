import { describe, expect, it } from 'vitest'
import { createProject, filterProjects, getYouTubeVideoId, type Project } from './projects'

const projects: Project[] = [
  { id: '1', title: 'The art of staying curious', source: 'YouTube', date: '2 hours ago', duration: '42:18', clips: 8, status: 'Ready', image: 'one.jpg', category: 'Podcast' },
  { id: '2', title: 'Building a creative practice', source: 'Upload', date: 'Yesterday', duration: '18:42', clips: 0, status: 'Processing', image: 'two.jpg', category: 'Interview' },
]

describe('getYouTubeVideoId', () => {
  it('accepts watch and short YouTube links', () => {
    expect(getYouTubeVideoId('https://www.youtube.com/watch?v=dQw4w9WgXcQ')).toBe('dQw4w9WgXcQ')
    expect(getYouTubeVideoId('https://youtu.be/dQw4w9WgXcQ?t=12')).toBe('dQw4w9WgXcQ')
  })

  it('rejects other hosts and malformed video identifiers', () => {
    expect(getYouTubeVideoId('https://youtube.com.evil.test/watch?v=dQw4w9WgXcQ')).toBeNull()
    expect(getYouTubeVideoId('https://youtube.com/watch?v=short')).toBeNull()
    expect(getYouTubeVideoId('not a url')).toBeNull()
  })
})

describe('project library', () => {
  it('creates a new project from a valid video link', () => {
    const project = createProject('https://youtu.be/dQw4w9WgXcQ', 123)
    expect(project).toMatchObject({ id: '123', source: 'YouTube', status: 'Processing', clips: 0 })
    expect(project.image).toContain('dQw4w9WgXcQ')
  })

  it('filters by search text and status', () => {
    expect(filterProjects(projects, 'curious', 'All').map((project) => project.id)).toEqual(['1'])
    expect(filterProjects(projects, '', 'Processing').map((project) => project.id)).toEqual(['2'])
  })
})

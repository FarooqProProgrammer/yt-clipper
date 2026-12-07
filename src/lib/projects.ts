export type ProjectStatus = 'Ready' | 'Processing' | 'Failed'
export type ProjectFilter = 'All' | ProjectStatus
export type Project = {
  id: string
  title: string
  source: string
  date: string
  duration: string
  clips: number
  status: ProjectStatus
  image: string
  category: string
}

const validVideoId = /^[A-Za-z0-9_-]{11}$/

export function getYouTubeVideoId(value: string): string | null {
  try {
    const url = new URL(value.trim())
    if (!['http:', 'https:'].includes(url.protocol)) return null
    const host = url.hostname.toLowerCase()
    let id: string | undefined | null
    if (host === 'youtu.be') id = url.pathname.split('/')[1]
    else if (host === 'youtube.com' || host === 'www.youtube.com' || host === 'm.youtube.com') {
      id = url.pathname === '/watch' ? url.searchParams.get('v') :
        ['/shorts/', '/live/', '/embed/'].find((path) => url.pathname.startsWith(path)) ? url.pathname.split('/')[2] : null
    }
    return id && validVideoId.test(id) ? id : null
  } catch {
    return null
  }
}

export function createProject(url: string, id: number): Project {
  const videoId = getYouTubeVideoId(url)
  if (!videoId) throw new Error('Enter a valid YouTube video link')
  return {
    id: String(id), title: 'New YouTube video', source: 'YouTube', date: 'Just now',
    duration: '—', clips: 0, status: 'Processing',
    image: `https://i.ytimg.com/vi/${videoId}/hqdefault.jpg`, category: 'New project',
  }
}

export function filterProjects(projects: Project[], query: string, filter: ProjectFilter): Project[] {
  const term = query.trim().toLowerCase()
  return projects.filter((project) =>
    (filter === 'All' || project.status === filter) &&
    (!term || `${project.title} ${project.category}`.toLowerCase().includes(term)),
  )
}

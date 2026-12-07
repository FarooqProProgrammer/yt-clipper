<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import {
  ArrowRight, Bell, ChevronDown, ChevronRight, CircleHelp,
  Clock3, Clapperboard, Film, FolderClosed, Grid2X2, LayoutDashboard, Link2,
  List, Menu, MoreHorizontal, Play, Plus, Search, Scissors, Settings2,
  Sparkles, Video, WandSparkles, X,
} from 'lucide-vue-next'
import UiButton from './components/ui/Button.vue'
import VideoEditor from './components/VideoEditor.vue'
import AiSettings from './components/AiSettings.vue'
import {
  fetchProject,
  fetchProjects,
  importYoutube,
  type ServerJob,
  type ServerProject,
} from './lib/api'
import { pollJob, type PollController } from './lib/jobPoller'
import { mapServerProject } from './lib/mappers'
import { createProject, filterProjects, getYouTubeVideoId, type Project, type ProjectFilter, type ProjectStatus } from './lib/projects'

const photos = {
  podcast: 'https://images.unsplash.com/photo-1590602847861-f357a9332bbc?w=900&q=85',
  interview: 'https://images.unsplash.com/photo-1556761175-b413da4baf72?w=900&q=85',
  creator: 'https://images.unsplash.com/photo-1492691527719-9d1e07e534b4?w=900&q=85',
  studio: 'https://images.unsplash.com/photo-1598488035139-bdbb2231ce04?w=900&q=85',
  city: 'https://images.unsplash.com/photo-1519501025264-65ba15a82390?w=900&q=85',
  landscape: 'https://images.unsplash.com/photo-1470770841072-f978cf4d019e?w=900&q=85',
  creative: 'https://images.unsplash.com/photo-1552664730-d307ca884978?w=900&q=85',
  desk: 'https://images.unsplash.com/photo-1497366754035-f200968a6e72?w=900&q=85',
}

const demoProjects: Project[] = [
  { id: '1', title: 'The art of staying curious', source: 'YouTube', date: '2 hours ago', duration: '42:18', clips: 8, status: 'Ready', image: photos.podcast, category: 'Podcast' },
  { id: '2', title: 'Building a creative practice', source: 'YouTube', date: 'Yesterday', duration: '58:34', clips: 0, status: 'Processing', image: photos.interview, category: 'Interview' },
  { id: '3', title: 'Ideas that change everything', source: 'YouTube', date: 'Yesterday', duration: '36:24', clips: 12, status: 'Ready', image: photos.creator, category: 'Talk' },
  { id: '4', title: 'Inside the creative process', source: 'YouTube', date: '2 days ago', duration: '1:02:16', clips: 6, status: 'Ready', image: photos.studio, category: 'Podcast' },
  { id: '5', title: 'A different way to see the city', source: 'Upload', date: '3 days ago', duration: '24:08', clips: 5, status: 'Ready', image: photos.city, category: 'Vlog' },
  { id: '6', title: 'Finding space to slow down', source: 'YouTube', date: '4 days ago', duration: '28:41', clips: 7, status: 'Ready', image: photos.landscape, category: 'Lifestyle' },
  { id: '7', title: 'The future of working together', source: 'YouTube', date: '5 days ago', duration: '47:15', clips: 9, status: 'Ready', image: photos.creative, category: 'Interview' },
  { id: '8', title: 'A better way to build', source: 'Upload', date: '1 week ago', duration: '32:50', clips: 4, status: 'Ready', image: photos.desk, category: 'Workshop' },
]

const projects = ref<Project[]>([...demoProjects])
const serverProjects = ref<Record<string, ServerProject>>({})
const usingLiveApi = ref(false)
const importing = ref(false)
const activeNav = ref('Dashboard')
const filter = ref<ProjectFilter>('All')
const query = ref('')
const view = ref<'grid' | 'list'>('grid')
const url = ref('')
const error = ref('')
const toast = ref('')
const selectedProject = ref<Project | null>(null)
const sidebarOpen = ref(false)
const editorOpen = ref(false)
const settingsOpen = ref(false)
const editorProject = ref<Project | null>(null)
const editorServerProject = ref<ServerProject | null>(null)
const pollers = new Map<string, PollController>()
let toastTimer: ReturnType<typeof setTimeout> | undefined

const displayedProjects = computed(() => filterProjects(projects.value, query.value, filter.value))
const featured = computed(() => projects.value.slice(0, 2))
const readyCount = computed(() => projects.value.filter((project) => project.status === 'Ready').length)

function statusText(status: ProjectStatus) {
  if (status === 'Ready') return 'Ready to edit'
  if (status === 'Failed') return 'Processing failed'
  return 'Generating clips'
}

function notify(message: string) {
  toast.value = message
  if (toastTimer) clearTimeout(toastTimer)
  toastTimer = setTimeout(() => { toast.value = '' }, 4000)
}

function upsertServerProject(server: ServerProject) {
  serverProjects.value = { ...serverProjects.value, [server.id]: server }
  const card = mapServerProject(server)
  const index = projects.value.findIndex((project) => project.id === server.id)
  if (index >= 0) projects.value.splice(index, 1, card)
  else projects.value.unshift(card)
}

function stopPoller(jobId: string) {
  pollers.get(jobId)?.stop()
  pollers.delete(jobId)
}

function trackJob(job: ServerJob) {
  stopPoller(job.id)
  const controller = pollJob(job.id, async (next) => {
    if (next.status === 'running' || next.status === 'queued') {
      const existing = serverProjects.value[next.projectId]
      if (existing && existing.status !== 'processing') {
        upsertServerProject({ ...existing, status: 'processing' })
      }
      return
    }
    stopPoller(next.id)
    try {
      const project = await fetchProject(next.projectId)
      upsertServerProject(project)
      if (next.status === 'completed') {
        notify(next.type === 'youtube_import'
          ? `Imported “${project.title}”. Ready to edit.`
          : `Finished processing “${project.title}”.`)
      } else {
        notify(next.error || `Job failed for “${project.title}”.`)
      }
    } catch {
      notify(next.error || 'A background job finished, but the project could not be refreshed.')
    }
  })
  pollers.set(job.id, controller)
}

async function refreshProjects() {
  try {
    const rows = await fetchProjects()
    usingLiveApi.value = true
    serverProjects.value = Object.fromEntries(rows.map((row) => [row.id, row]))
    projects.value = rows.length ? rows.map(mapServerProject) : [...demoProjects]
    if (!rows.length) usingLiveApi.value = false
  } catch {
    usingLiveApi.value = false
    if (!projects.value.length) projects.value = [...demoProjects]
  }
}

async function importVideo() {
  if (!getYouTubeVideoId(url.value)) {
    error.value = 'Enter a valid YouTube video link to get started.'
    return
  }
  const link = url.value.trim()
  importing.value = true
  error.value = ''
  try {
    const result = await importYoutube(link, 'Create a concise highlight storyboard')
    usingLiveApi.value = true
    upsertServerProject(result.project)
    trackJob(result.job)
    url.value = ''
    filter.value = 'All'
    query.value = ''
    notify(`Import started for “${result.project.title}”.`)
  } catch (cause) {
    const message = cause instanceof Error ? cause.message : 'youtube_import_failed'
    if (message === 'youtube_import_failed' || message.includes('Failed to fetch')) {
      projects.value.unshift(createProject(link, Date.now()))
      url.value = ''
      filter.value = 'All'
      query.value = ''
      notify('Backend offline. Added a local preview card instead of importing media.')
    } else {
      error.value = message
    }
  } finally {
    importing.value = false
  }
}

function openProject(project: Project) { selectedProject.value = project }

async function openEditor(project: Project | null = null) {
  editorProject.value = project
  selectedProject.value = null
  sidebarOpen.value = false
  editorOpen.value = true
  activeNav.value = 'Editor'
  editorServerProject.value = null
  if (!project) return
  const cached = serverProjects.value[project.id]
  if (cached) {
    editorServerProject.value = cached
    return
  }
  if (!project.id.startsWith('prj_')) return
  try {
    const server = await fetchProject(project.id)
    upsertServerProject(server)
    editorServerProject.value = server
  } catch {
    notify('Could not load the saved project. Opening the local editor instead.')
  }
}

async function closeEditor() {
  editorOpen.value = false
  activeNav.value = 'Dashboard'
  editorServerProject.value = null
  await refreshProjects()
}

function focusImport() {
  window.scrollTo({ top: 0, behavior: 'smooth' })
  document.querySelector<HTMLInputElement>('.import-form input')?.focus()
}

function setNav(item: string) {
  activeNav.value = item
  sidebarOpen.value = false
  if (item === 'Editor') { void openEditor(); return }
  if (item === 'Settings') { settingsOpen.value = true; return }
  if (item === 'Projects') { filter.value = 'All'; document.getElementById('projects')?.scrollIntoView({ behavior: 'smooth' }) }
  else if (item === 'Clips') { filter.value = 'Ready'; document.getElementById('projects')?.scrollIntoView({ behavior: 'smooth' }) }
  else if (item !== 'Dashboard') notify(`${item} will be available when the full product is connected.`)
  else window.scrollTo({ top: 0, behavior: 'smooth' })
}

function onKeydown(event: KeyboardEvent) {
  if (event.key === 'Escape') { selectedProject.value = null; sidebarOpen.value = false }
}

onMounted(() => { void refreshProjects() })
onBeforeUnmount(() => {
  if (toastTimer) clearTimeout(toastTimer)
  for (const controller of pollers.values()) controller.stop()
  pollers.clear()
})
</script>

<template>
  <VideoEditor
    v-if="editorOpen"
    :project-id="editorServerProject?.id || ''"
    :project-title="editorServerProject?.title || editorProject?.title || 'Flower study'"
    :project-image="editorServerProject?.posterUrl || editorProject?.image || ''"
    :media-url="editorServerProject?.mediaUrl || ''"
    :initial-project="editorServerProject"
    @close="closeEditor"
    @settings="settingsOpen = true"
    @saved="upsertServerProject"
  />
  <AiSettings v-if="settingsOpen" @back="settingsOpen = false" />
  <div v-if="!editorOpen" class="app-shell" @keydown="onKeydown">
    <aside class="sidebar" :class="{ open: sidebarOpen }" aria-label="Main navigation">
      <div class="brand">
        <div class="brand-mark"><Scissors :size="17" :stroke-width="2.8" /></div>
        <div class="brand-name">clip<span>craft</span><span style="color:#f4f4f5">.</span></div>
      </div>
      <button class="workspace-picker" type="button" @click="notify(usingLiveApi ? 'Connected to the local Python API.' : 'Using local preview data until the API is online.')">
        <span class="workspace-icon">CC</span><span>{{ usingLiveApi ? 'Live workspace' : 'Preview workspace' }}</span><ChevronDown class="chevron" :size="14" />
      </button>
      <p class="nav-label">Workspace</p>
      <nav class="nav-group">
        <button v-for="item in [{ name: 'Dashboard', icon: LayoutDashboard }, { name: 'Projects', icon: FolderClosed }, { name: 'Editor', icon: Film }, { name: 'Clips', icon: Scissors }]" :key="item.name" type="button" class="nav-link" :class="{ active: activeNav === item.name }" @click="setNav(item.name)">
          <component :is="item.icon" :size="17" :stroke-width="1.8" /><span>{{ item.name }}</span><span v-if="item.name === 'Projects'" class="nav-count">{{ projects.length }}</span>
        </button>
      </nav>
      <div class="nav-divider" />
      <p class="nav-label">Explore</p>
      <nav class="nav-group">
        <button v-for="item in [{ name: 'Templates', icon: Film }, { name: 'Brand kit', icon: Sparkles }]" :key="item.name" type="button" class="nav-link" @click="setNav(item.name)"><component :is="item.icon" :size="17" :stroke-width="1.8" /><span>{{ item.name }}</span></button>
      </nav>
      <div class="sidebar-spacer" />
      <div class="sidebar-bottom">
        <button class="nav-link" type="button" @click="setNav('Help center')"><CircleHelp :size="17" :stroke-width="1.8" /><span>Help center</span></button>
        <button class="nav-link" type="button" @click="setNav('Settings')"><Settings2 :size="17" :stroke-width="1.8" /><span>Settings</span></button>
      </div>
      <button class="profile" type="button" @click="notify('Auth and billing are intentionally excluded from this build.')" style="background:none;border-left:0;border-right:0;border-bottom:0;color:inherit;text-align:left;width:calc(100% - 8px)">
        <span class="avatar">JD</span><span class="profile-info"><span class="profile-name">Jamie Davis</span><span class="profile-plan">Local studio</span></span><MoreHorizontal :size="17" />
      </button>
    </aside>

    <main class="main-area">
      <header class="topbar">
        <div class="breadcrumbs"><button class="icon-button mobile-menu" type="button" aria-label="Open navigation" @click="sidebarOpen = !sidebarOpen"><Menu :size="20" /></button><span>Workspace</span><ChevronRight :size="13" /><strong>{{ activeNav }}</strong></div>
        <div class="top-actions"><span class="date-label">{{ usingLiveApi ? 'API connected' : 'Preview mode' }}</span><button class="icon-button" type="button" aria-label="Refresh projects" @click="refreshProjects"><Bell :size="17" /></button><button class="top-avatar" type="button" aria-label="Account" @click="notify('Signed in as local studio (no auth).')">JD</button></div>
      </header>

      <div class="content">
        <section class="welcome"><div><div class="eyebrow"><Sparkles class="spark" :size="14" /> Your studio, ready when you are</div><h1>Good morning, Jamie <span aria-hidden="true">✳</span></h1><p>Paste a YouTube link, import it, then open the editor.</p></div><span class="date-label">Monday, December 7, 2026</span></section>

        <section class="hero" aria-labelledby="hero-heading">
          <div class="hero-copy"><span class="hero-tag"><WandSparkles :size="12" /> CREATE WITH AI</span><h2 id="hero-heading">Great stories deserve<br />a second moment.</h2><p>Paste a YouTube link. Import media, then edit with AI.</p>
            <form class="import-form" novalidate @submit.prevent="importVideo"><Link2 class="link-icon" :size="16" /><input v-model="url" type="url" aria-label="YouTube video link" placeholder="Paste a YouTube video link here..." :disabled="importing" @input="error = ''" /><button type="submit" :disabled="importing">{{ importing ? 'Importing…' : 'Create clips' }} <ArrowRight :size="12" style="display:inline;vertical-align:-2px;margin-left:3px" /></button></form>
            <p v-if="error" class="form-error" role="alert">{{ error }}</p>
          </div>
          <div class="hero-art" aria-hidden="true"><div class="hero-film"><Clapperboard :size="14" /> From long form to standout moments</div></div>
        </section>

        <section aria-labelledby="continue-heading">
          <div class="section-head"><div><h2 id="continue-heading">Pick up where you left off</h2><p class="section-subtitle">Your latest projects, one click away.</p></div><button class="section-link" type="button" @click="setNav('Projects')">View all projects <ArrowRight :size="14" /></button></div>
          <div class="featured-grid">
            <button v-for="project in featured" :key="project.id" class="featured-card" type="button" @click="openProject(project)">
              <div class="featured-image"><img :src="project.image" :alt="project.title" /><span class="featured-play"><Play :size="12" fill="currentColor" /></span></div>
              <div class="featured-info"><span class="status" :class="project.status.toLowerCase()"><span class="status-dot" /> {{ statusText(project.status) }}</span><h3>{{ project.title }}</h3><p>{{ project.source }} · {{ project.duration }}</p><template v-if="project.status === 'Processing'"><div class="progress-caption"><span>Analyzing moments</span><span>…</span></div><div class="progress-track"><span /></div></template><div v-else class="progress-caption"><span>{{ project.clips }} clips found</span><ArrowRight :size="15" /></div></div>
            </button>
          </div>
        </section>

        <section id="projects" aria-labelledby="projects-heading">
          <div class="section-head"><div><h2 id="projects-heading">Your projects <span style="color:#686970;font-weight:600;font-size:13px;margin-left:5px">{{ projects.length }}</span></h2><p class="section-subtitle">All your videos, all in one place.</p></div><UiButton size="sm" type="button" @click="focusImport"><Plus :size="14" /> New project</UiButton></div>
          <div class="section-toolbar"><div class="filters" aria-label="Filter projects"><button v-for="option in ['All', 'Ready', 'Processing'] as ProjectFilter[]" :key="option" type="button" class="filter-button" :class="{ selected: filter === option }" :aria-pressed="filter === option" @click="filter = option">{{ option }} <span v-if="option === 'Ready'" style="opacity:.6;margin-left:2px">{{ readyCount }}</span></button></div><div class="toolbar-right"><label class="search-box"><Search :size="15" /><input v-model="query" type="search" placeholder="Search projects" aria-label="Search projects" /></label><div class="view-toggle" aria-label="Project view"><button type="button" :class="{ on: view === 'grid' }" aria-label="Grid view" :aria-pressed="view === 'grid'" @click="view = 'grid'"><Grid2X2 :size="14" /></button><button type="button" :class="{ on: view === 'list' }" aria-label="List view" :aria-pressed="view === 'list'" @click="view = 'list'"><List :size="15" /></button></div></div></div>
          <div v-if="displayedProjects.length" :class="view === 'grid' ? 'project-grid' : 'project-list'">
            <button v-for="project in displayedProjects" :key="project.id" class="project-card" type="button" @click="openProject(project)"><div class="thumb"><img :src="project.image" :alt="project.title" loading="lazy" /><span class="duration">{{ project.duration }}</span></div><div class="card-body"><div class="card-category">{{ project.category }}</div><h3 class="card-title">{{ project.title }}</h3><div class="card-foot"><span>{{ project.date }}</span><span :class="{ 'ready-count': project.status === 'Ready' }"><Scissors v-if="project.status === 'Ready'" :size="12" /><Clock3 v-else :size="12" /> {{ project.status === 'Ready' ? `${project.clips} clips` : project.status }}</span></div></div></button>
          </div>
          <div v-else class="empty-state"><Search :size="23" /><h3>No projects found</h3><p>Try another search or switch filters.</p></div>
        </section>
        <div class="bottom-note"><span>Designed for the moments worth keeping. <strong>Clipcraft</strong> skips auth and billing in this build.</span><span>Made for creators, by creators.</span></div>
      </div>
    </main>

    <div v-if="selectedProject" class="modal-backdrop" @click.self="selectedProject = null"><section class="detail-modal" role="dialog" aria-modal="true" :aria-label="selectedProject.title"><div class="modal-image"><img :src="selectedProject.image" :alt="selectedProject.title" /><button class="modal-close" type="button" aria-label="Close project details" @click="selectedProject = null"><X :size="16" /></button></div><div class="modal-content"><span class="status" :class="selectedProject.status.toLowerCase()"><span class="status-dot" /> {{ statusText(selectedProject.status) }}</span><h2>{{ selectedProject.title }}</h2><p>{{ selectedProject.category }} · {{ selectedProject.source }} · {{ selectedProject.date }}</p><div class="modal-meta"><span><Video :size="15" /> {{ selectedProject.duration }} video</span><span><Scissors :size="15" /> {{ selectedProject.clips }} clips found</span></div><div class="modal-actions"><button type="button" @click="openEditor(selectedProject)">Open editor <ArrowRight :size="13" style="display:inline;vertical-align:-2px;margin-left:4px" /></button><button class="secondary" type="button" @click="selectedProject = null">Close</button></div></div></section></div>
    <div v-if="toast" class="toast" role="status">{{ toast }}</div>
  </div>
</template>

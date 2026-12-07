# AI storyboard editor design

## Intent
A creator describes an edit in ordinary language, reviews an AI generated storyboard, then applies its cuts, captions, and aspect ratio to the existing local video editor. The video stays under the creator's control: applying a storyboard is an explicit action.

## Scope
- Right side agent panel in the editor with prompt, planning state, storyboard beats, source time ranges, and Apply action.
- Python FastAPI service analyzes the submitted video with FFmpeg frame samples and audio transcription when available, then asks a configured model for structured storyboard JSON.
- Existing timeline receives source ranges as clips and remaps captions to output time. Browser export renders the resulting edit.
- Dedicated AI Settings page stores provider, model, and an encrypted API key in PostgreSQL. The key never appears in a GET response or browser storage.
- Prisma schema and migrations own table structure; Python uses psycopg for runtime queries. Vite proxies `/api` to FastAPI.
- Without a configured model, a visibly labeled local timing draft can still be reviewed and applied. It does not claim to understand video content.

## Constraints and boundaries
- Vue 3, shadcn style controls, pnpm, Python, PostgreSQL, Prisma migration tooling.
- No account system exists yet, so the configuration is a single local workspace configuration. Run the API on localhost; authentication is required before exposing it publicly.
- Media upload is temporary for storyboard analysis and deleted afterward. Existing YouTube URL cards are preview data and cannot supply source media without a later ingestion backend.
- AI output is untrusted: validate durations, count and sizes of beats, aspect ratio, and captions before preview or applying edits.
- Export is currently browser MediaRecorder in real time; server MP4 rendering and durable project storage are later phases.

## Approaches
1. **Python API plus Prisma migrations and psycopg runtime (chosen).** Keeps media processing in Python and honors Prisma/PostgreSQL schema management. Requires an explicit shared table contract.
2. Node Prisma API plus Python worker. Better direct Prisma client usage but introduces a second runtime service; the user requested Python as the backend.
3. Browser only prompt templates. Fast to demo but cannot produce a content-aware storyboard, so it remains a labeled fallback only.

## User flow
1. Open Editor from the dashboard and use the bundled sample or upload a local video.
2. Describe desired story, pace, format, and optional text to the right side agent.
3. The agent returns a summary and ordered beats with source in/out times. The creator reviews the plan.
4. Apply replaces the local timeline segments and captions and sets canvas ratio. The creator can then manually trim, split, or export.
5. Settings lets the creator configure model credentials on the local server. Missing credentials are reported clearly.

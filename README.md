# Clipcraft

A Vue 3 YouTube clipping workspace with a CapCut-style editor and a right-side AI agent that turns a prompt into a reviewable storyboard, then applies cuts, captions, and aspect ratio to the timeline.

## Stack

- Frontend: Vue 3, TypeScript, Tailwind, shadcn-style controls (Reka UI), pnpm
- Backend: Python FastAPI, FFmpeg/FFprobe, OpenAI-compatible vision model
- Database: PostgreSQL with Prisma schema/migrations; Python uses psycopg at runtime

## Run the frontend

```powershell
pnpm install
pnpm approve-builds @prisma/engines prisma
pnpm dev
```

Open the local Vite URL. From the sidebar:

- **Editor** opens the video editor with a sample clip
- **Settings** opens the AI configuration page

Vite proxies `/api` to `http://127.0.0.1:8000`.

## Run the AI backend

1. Install Python 3.10+, FFmpeg, FFprobe, and PostgreSQL.
2. Apply the Prisma migration:

```powershell
$env:DATABASE_URL = 'postgresql://USER:PASSWORD@localhost:5432/clipcraft'
pnpm db:migrate
```

3. Start FastAPI from `backend`:

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
$env:DATABASE_URL = 'postgresql://USER:PASSWORD@localhost:5432/clipcraft'
$env:AI_CONFIG_ENCRYPTION_KEY = (python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())")
# optional fallback until a key is saved in Settings:
$env:OPENAI_API_KEY = 'your-api-key'
python -m uvicorn main:app --reload --host 127.0.0.1 --port 8000
```

Keep the generated Fernet key somewhere durable outside git. Changing it makes previously stored API keys unreadable.

4. Open **Settings** in the app, choose a vision model, paste your API key, and save.

## Editor and AI agent

- Upload a local video or use the bundled sample
- Describe the edit in the right-side **AI agent** panel
- Review the storyboard (summary, aspect ratio, scene times, captions)
- Click **Apply storyboard** to replace timeline cuts and text
- Use **Inspector** for manual trim, text, ratio, and audio controls
- Export saves the project and renders an MP4 on the server (FFmpeg worker); you can keep editing or close the dialog while it runs, then download from the Export button. Image overlays are not in server exports yet. Without a saved project, for local uploads, or when the API is offline, it falls back to a browser-rendered WebM/MP4 recording while the tab stays open

If the Python API is offline or has no key, the agent offers a clearly labeled **local timing draft**. That draft is content-unaware and only partitions by duration.

YouTube URL cards on the dashboard are preview projects. They do not download source media yet; upload a local file into the editor for real edits.

## Verify

```powershell
pnpm test
pnpm build
pnpm db:validate
cd backend; python -m pytest -q
```

## Docs

- Design: [docs/superpowers/specs/2026-12-07-ai-storyboard-design.md](docs/superpowers/specs/2026-12-07-ai-storyboard-design.md)
- Plan: [docs/superpowers/plans/2026-12-07-ai-clipping-integration.md](docs/superpowers/plans/2026-12-07-ai-clipping-integration.md)
- Backend: [backend/README.md](backend/README.md)

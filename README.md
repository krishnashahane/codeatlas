# CodeAtlas

[![Quality checks](https://github.com/krishnashahane/codeatlas/actions/workflows/quality.yml/badge.svg)](https://github.com/krishnashahane/codeatlas/actions/workflows/quality.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

CodeAtlas draws maps of a codebase. Give it a ZIP file or a public GitHub link, and it shows you how the code fits together.

You get three interactive views:

- **Architecture map:** the folders in the project and which ones depend on each other.
- **Dependency graph:** which files import which files and outside packages.
- **Knowledge graph:** the classes, functions and variables, and how they connect. You can search this one.

It reads Python, JavaScript and TypeScript. It never runs the code you give it, and it does not use AI or send your code to another service.

## What you need

- [Python](https://www.python.org/downloads/) 3.11 or newer
- [Node.js](https://nodejs.org/) 22.12 or newer
- [Git](https://git-scm.com/downloads)

## Get started

CodeAtlas has two parts, a backend and a frontend. Each one runs in its own terminal.

**1. Download the project**

```bash
git clone https://github.com/krishnashahane/codeatlas.git
cd codeatlas
```

**2. Start the backend**

On macOS or Linux:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --port 8000
```

On Windows (PowerShell):

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn app.main:app --port 8000
```

**3. Start the frontend**

Open a second terminal in the same folder:

```bash
npm install
npm run dev
```

**4. Open the app**

Go to `http://127.0.0.1:5173`, then upload a ZIP file or paste a GitHub link such as `https://github.com/krishnashahane/codeatlas`.

In a graph, scroll to zoom, drag the background to move around, and point at a dot to see its details.

## If something goes wrong

| Problem | What to do |
| --- | --- |
| "Could not reach the CodeAtlas backend" or "Make sure the CodeAtlas backend is running" | Check that the backend terminal is still running. |
| "Address already in use" on port 8000 | Start the backend with `--port 8001`, then start the frontend with `CODEATLAS_API_TARGET=http://127.0.0.1:8001 npm run dev`. In PowerShell, run `$env:CODEATLAS_API_TARGET="http://127.0.0.1:8001"` first, then `npm run dev`. |
| "GitHub repository could not be cloned" | Check the link, and make sure the repository is public. |
| "Upload rate limit exceeded" | Wait a minute and try again. |
| A yellow notice says a limit was reached | The project is very large, or has very large files, so part of it is missing from the graphs. |

## Settings

The defaults work without any setup. To change them, copy `.env.example` to `.env`, edit it, and add `--env-file .env` to the `uvicorn` command.

| Setting | Meaning | Default |
| --- | --- | --- |
| `CODEATLAS_CORS_ORIGINS` | Websites allowed to call the API from a browser, separated by commas | `http://127.0.0.1:5173,http://localhost:5173` |
| `CODEATLAS_UPLOADS_PER_MINUTE` | Uploads allowed per IP address per minute | `10` |

Two more settings belong to the frontend. Set them in the terminal before running the `npm` command:

| Setting | Meaning |
| --- | --- |
| `CODEATLAS_API_TARGET` | Backend address used by `npm run dev` and `npm run preview` |
| `VITE_API_URL` | Backend address built into the site by `npm run build`, if it is on a different domain |

## Limits

These keep one large upload from using up the whole computer.

| Limit | Value |
| --- | ---: |
| ZIP file | 50 MB |
| Entries in a ZIP file | 50,000 |
| Source files analyzed | 5,000 |
| Size of one source file | 2 MB (larger files are skipped) |
| Total source code analyzed | 50 MB |
| GitHub download | 500 MB and 120 seconds |
| Each graph | 5,000 dots and 10,000 lines |
| Saved results | 32 at a time, for up to 1 hour |

## Security and privacy

- Uploaded code is read as text and never run.
- The uploaded files are deleted as soon as the analysis finishes. Only the results stay in memory, and they expire.
- ZIP files with unsafe paths are rejected. Only source files are unpacked, and links are ignored.
- GitHub links must be public `https://github.com/OWNER/REPOSITORY` addresses. CodeAtlas never uses your Git passwords or settings.
- Names from the analyzed code are escaped, so they cannot inject anything into the page.
- Error details stay in the backend log and are not shown to visitors.

CodeAtlas has no login. It is made to run on your own computer. If you put it on the internet, place it behind a reverse proxy with HTTPS and access control.

Found a security problem? See [SECURITY.md](SECURITY.md).

## Good to know

- JavaScript and TypeScript are read with pattern matching, not a full parser, so unusual code may be missed.
- Imports are followed when they are relative (`./file`) or start with `@/` or `~/`. Other custom path aliases are not recognized.
- For Python, only imports at the top level of a file are counted.
- A line between two functions is drawn only when the name clearly matches one place in the code.
- Results are kept in memory, so restarting the backend clears them. Run a single backend process.

## Use the API directly

| Request | What it does |
| --- | --- |
| `GET /api/health` | Checks that the backend is running |
| `POST /api/upload` | Analyzes a ZIP file |
| `POST /api/upload/github` | Analyzes a public GitHub repository |
| `GET /api/analysis/{session_id}` | Returns the results |

```bash
# Analyze a ZIP file
curl -F "file=@repository.zip" http://127.0.0.1:8000/api/upload

# Analyze a GitHub repository
curl -H "Content-Type: application/json" \
  -d '{"github_url":"https://github.com/krishnashahane/codeatlas"}' \
  http://127.0.0.1:8000/api/upload/github

# Get the results, using the session_id from either command above
curl http://127.0.0.1:8000/api/analysis/SESSION_ID
```

While the backend is running, full API documentation is at `http://127.0.0.1:8000/docs`.

## Work on the code

```text
app/      Backend (FastAPI): uploads, code parsing, graph building
src/      Frontend (React and D3): upload form and graph views
public/   Static files
tests/    Backend and frontend tests
```

Run these before you send a change:

```bash
pip install -r requirements-dev.txt
pytest -q
ruff check app tests
npm test
npm run build
```

## License

[MIT](LICENSE)

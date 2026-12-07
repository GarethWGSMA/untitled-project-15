# Change Merger AI

Merges tracked-change change requests (CRs) into a target Word draft. You upload a target `.docx` and a `.zip` of CR `.docx` files. The tool copies each CR's tracked changes into a copy of the target, as tracked changes, so the draft shows who changed what.

> Generated with **Understand Studio**, an AI app builder by [Understand Tech](https://understand.tech).

- **Frontend:** React, TypeScript, Vite, Tailwind CSS (shadcn-style components), Lucide icons.
- **Backend:** FastAPI (Python). Word files are edited at the XML level with `lxml`.
- **AI:** GPT-4.1 through the Understand Tech API. It is only a last-resort judge that picks one paragraph from a short list the code builds. It never writes document text. See [How it works](frontend/HOW_IT_WORKS.md).
- **Storage:** the merge feature stores nothing. The draft and the CSV reports are returned in the response. The app still starts a database service from the project template, which only holds request analytics.

---

## How it works

See [How it works](frontend/HOW_IT_WORKS.md). It starts with how a CR must be formatted, then explains how the tool finds the section and paragraph, when the AI is called, how tracked changes are placed, and why you may see particular results. The same page is shown in the app under **How it works**.

Anyone changing the project, person or AI agent, must follow [PROJECT_RULES.md](PROJECT_RULES.md). In short: when a change alters how the merge works, update `frontend/HOW_IT_WORKS.md` in the same change.

---

## Quick start

You need **Docker** with the Compose plugin ([Docker Desktop](https://docs.docker.com/desktop/) on macOS and Windows, [Docker Engine](https://docs.docker.com/engine/install/) on Linux). Check with `docker --version` and `docker compose version`.

From the repo root:

```bash
docker compose up --build
```

If `.env` is missing, copy `.env.example` to `.env` and fill in the values below.

- **Frontend:** [http://localhost:5173](http://localhost:5173) (change with `FRONTEND_PORT`)
- **Backend:** [http://localhost:8000](http://localhost:8000) (change with `BACKEND_PORT`)

The frontend hot-reloads on file changes, and the backend reloads on Python file changes. To stop the app run `docker compose down`. Adding `-v` also removes the database volume, which only holds request analytics.

After changing `backend/requirements.txt` or `frontend/package.json`, rebuild with `docker compose up --build`.

---

## Environment

Configuration lives in `.env` at the repo root.

| Variable | Used for | Needed? |
|---|---|---|
| `UT_API_KEY` | Bearer key for the Understand Tech API. The AI judge uses it. | **Yes**, for the AI step. Without it the AI cannot be called, so changes the rules cannot place are listed as not applied. |
| `UNDERSTAND_API_URL` | Understand Tech API host. Set by the platform when the app is created. There is no default. | **Yes**, with `UT_API_KEY` |
| `UT_ENCRYPTION_SECRET` | Only for projects with Understand Tech encryption enabled. | Only if present |
| `PROJECT_ID`, `MONGO_DB` | Set by the platform for the project template and database service. | Leave as seeded |
| `UT_LLM_BASE_URL`, `LLM_MODE`, `AI_MODEL` | Settings for the template's chat helpers (`claude_examples.py`). The merge feature does not call them. | No |

The `.env` is seeded for use inside Studio. It holds a per-app key, so never commit it (it is git-ignored).

### Running outside Studio

The merge feature needs only `UT_API_KEY` and `UNDERSTAND_API_URL`, both pointing at the Understand Tech API. `UT_LLM_BASE_URL` points at a Studio-local proxy that does not exist on other machines. The merge does not use it, so you can ignore or remove it.

---

## Project structure

```
.
├── backend/
│   ├── app/
│   │   ├── main.py            # FastAPI app, health route, analytics and error tracking
│   │   ├── routes_merge.py    # /api/merge, /api/ai-check, /api/version; upload limits and AI answer cache
│   │   ├── docx_merge.py      # The merge engine: sections, paragraph matching, tracked-change placement
│   │   ├── ai_judge.py        # The closed-option AI judge (GPT-4.1, 40-decision cap)
│   │   ├── diagrams.py        # Copying and classifying diagrams and pictures
│   │   ├── ut_api_v3.py       # Understand Tech API v3 client
│   │   ├── config.py          # Settings read from .env
│   │   └── claude_examples.py, ut_rag.py, ut_usage.py, analytics.py, error_tracker.py   # template and builder helpers
│   ├── tests/                 # Regression tests for the merge engine
│   ├── Dockerfile
│   └── requirements.txt
├── frontend/
│   ├── HOW_IT_WORKS.md        # The how-it-works page (shown in the app and on GitHub)
│   ├── src/
│   │   ├── App.tsx            # Upload, review and download screens
│   │   ├── HowItWorks.tsx     # The "How it works" panel
│   │   └── components/ui/     # shadcn-style primitives
│   ├── package.json
│   ├── vite.config.ts         # Proxies /api/* to the backend
│   └── Dockerfile
├── docker-compose.yml         # frontend, backend and database services
├── PROJECT_RULES.md           # Rules for anyone changing the project
├── .env.example
└── README.md
```

---

## Tests

Tests live in `backend/tests/` and are run from `backend/`, for example:

```bash
cd backend
python -m tests.test_ai_judge
python -m tests.test_tables_and_retype
```

See the first line of each file in `backend/tests/` for how to run it.

---

## License

This repo ships with a **placeholder `LICENSE` file**. Replace it with the full text of the license you choose (for example [MIT](https://opensource.org/licenses/MIT) or [Apache 2.0](https://www.apache.org/licenses/LICENSE-2.0)). Not sure? See [choosealicense.com](https://choosealicense.com/).

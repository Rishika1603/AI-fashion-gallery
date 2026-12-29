# Progress: AI Fashion Gallery

Repo: https://github.com/Rishika1603/AI-fashion-gallery
Last updated: 2026-12-29

## Status

| Step | Work | Status |
|---|---|---|
| 0 | Read the code | Done |
| 1 | Connect the LangGraph workflow to `/api/chat` | Code written; tested with real LangGraph; real Gemini test still to do |
| 1b | Make product links in chat open (extra step) | Code written; test on the real app still to do |
| 2 | Fix the retry step | Code written and audited; real Gemini test still to do |
| 3 | Pass chat history | Not started |
| 4 | Improve the database search fallback | Not started |
| 5 | Add `langgraph` to `backend/requirements-deploy.txt` | Done together with step 1 |
| 8a | Prepare the backend for Cloud Run (photo search) | Code written and audited; not deployed |
| 8b | Put all products into Pinecone | Script written and audited; Rishika needs to run it in Colab |
| 6 | Add tests | Not started |
| 7 | Add a RAG quality check | Not started |

Working branch: `feature/langgraph-chat`, with a draft pull request into `feature/render-vercel-deploy`.

**Do not merge until step 4 is done.** The workflow's database search is weaker than the search the old chat used.

## How we work

- One step at a time.
- Explain the code in simple English after each step.
- Ask one interview question after each step.
- Ask before going ahead if anything is unclear.
- Use Opus to plan, Sonnet to write the code and Opus to audit it, where agents are available.
- Update this file after each step.

## Decisions made

- If the workflow fails, `/api/chat` shows a friendly error. It does not fall back to the old chat.
- Changes are delivered as a new branch and a pull request.
- Build on `feature/render-vercel-deploy`. This is the project's main working branch.
- Tests run in Claude's workspace, once network access is on.

- Step 5 was done together with step 1.
- Step 2: retry when the search finds 0 products. The second try is a keyword search. Only 1 retry per message.

- Move the backend to Google Cloud Run, because photo search needs more memory than Render's free 512 MB. The website stays on Render.
- Run the indexing script in Google Colab.
- Use a new Pinecone index, `fashion-gallery-v2`. The old index `fashion-gallery` (500 old records) stays as a backup.

## Decisions still open

- None right now.

## Deployment (checked on Render)

- Backend: Render, free plan, Docker, built from `backend/Dockerfile`.
- Frontend: Render static site, built from `frontend/`.
- Both deploy from `feature/render-vercel-deploy`, not `main`.
- Auto-deploy is on, so merging into that branch updates the live site.
- That branch has everything in `main` plus 3 commits.
- `backend/Dockerfile` installs `requirements-deploy.txt`.
- The files for steps 1 to 5 (`moa_orchestrator.py`, `chat_service.py`, `requirements-deploy.txt`, `ChatBot.tsx`) are the same on both branches.

## Step 8a: what changed

Branch: `feature/cloud-run`

- `backend/embeddings.py`: fixed the `import logger` crash. A model that fails to load now gives a clear error.
- `backend/main.py`: the gallery always reads products from the database. Before, turning on photo search would have switched it to Pinecone.
- `backend/main.py`: photo search returns 400 for a bad image and 503 when the AI model fails.
- `backend/Dockerfile`: with `INSTALL_ML=1`, the AI model is saved inside the image.
- `cloudbuild.yaml`: photo search on, 4 GB memory, at most 1 server to limit cost, fixed the image tag, and keys read from Secret Manager.

Checked with the real FastAPI and database packages: the gallery shows all 7,500 products, and photo search gives the right errors. With the real torch package and a same-size test model, memory peaked at 1.76 GB.

Not checked yet: the Docker build, the real AI model, real Pinecone, and Cloud Run itself.

**Before going live:**

- Run step 8b in Colab until it shows `Failed: 0`. If the index only holds a few products, photo search and chat would only see those.
- Set a strong `ADMIN_KEY`. Without it, the admin password is a weak default.
- Add rate limits to `/api/chat` and the admin login. Neither has one.
- Photo results will mostly show "100% match", because the score scale was made for text search.

## Step 8b: what changed

- `backend/index_catalog.py`: reads each product from the database, downloads its photo, makes an embedding and saves it in Pinecone. It uses the same ID and price as the database. It can be run again and skips products already added.
- `backend/embeddings.py`: new `get_image_embeddings()` handles many photos at once.
- `notebooks/index_products.ipynb`: runs the script in Google Colab.
- `cloudbuild.yaml`: Cloud Run will use the index `fashion-gallery-v2`.

Tested with the real Pinecone package against a stand-in server: trial run, resume, broken photo and failed upload. Not tested with real Pinecone, real photos or the real AI model.

**Deploy to Cloud Run only after a full run shows `Failed: 0`.**

## Step 1: what changed

- `backend/main.py`: `/api/chat` calls `run_session()` from the workflow. If that fails, the user sees a friendly message, which is not saved to chat history.
- `backend/moa_orchestrator.py`:
  - The prompt now has the `[Name](product:ID)` link rule.
  - Match scores show correctly.
  - If both searches fail, the user gets the friendly message, not "no products found".
  - The full prompt is no longer written to the logs when Gemini returns nothing.
- `backend/requirements-deploy.txt`: added `langgraph>=0.2.11,<2`.
- `backend/chat_service.py` is no longer used by `/api/chat`. It stays for now because step 4 can reuse its search.

Checked with small stand-ins for LangGraph, the database and Gemini: normal reply, vector search down, both searches down, Gemini error, LangGraph missing. All five passed.

Checked later with the real LangGraph 1.3.6 and the real `/api/chat` route.

Not checked yet: real Gemini replies, the Docker build, and memory use on Render's 512 MB plan.

## Step 1b: what changed

- `backend/main.py`: `GET /api/products/{id}` now reads the product from the database when vector search is off, or when Pinecone does not have that product. Before, it always returned 404 on Render.
- The product list and the single product now share one helper, `_product_from_row()`.
- IDs that are not plain numbers return "not found".

Checked with the real catalog data and a stand-in database: all 7,500 products open, and 7 bad IDs return "not found".

## Step 2: what changed

- `backend/moa_orchestrator.py`:
  - New path: `researcher` -> `prepare_retry` -> `researcher` -> `synthesizer`. It is used only when the first search finds 0 products.
  - `retry_count` and `MAX_RETRIES = 1` stop it from looping.
  - `_after_researcher` now only reads the state. `_after_synthesizer` is removed.
  - After a retry, the prompt warns Gemini that some results may not match.
  - `research_sources` now names the search that was really used.
- `backend/chat_service.py`: `_catalog_text_search` can now raise errors, so "search broke" does not look like "no products". It also returns likes and style code.

Checked with real LangGraph, the real `/api/chat` route and all 7,500 products, with a stand-in for Gemini:

| Case | Searches | Gemini calls |
|---|---|---|
| First search finds products | 1 | 1 |
| Retry finds products | 2 | 1 |
| Nothing found | 2 | 1 |
| A search breaks | 1 or 2 | 0, friendly error shown |

Not checked yet: real Gemini replies, vector search, Postgres, the Docker build.

## Findings

### Step 1: workflow
- Still open: a database error while saving a chat message returns a 500 error.
- Still open: every customer message is written to the logs.
- `_format_research_findings` always returns text, so the "nothing found" reply is never used.

### Step 2: retry (fixed)
- Before, nothing started a retry. When one was forced, it looped about 5,000 times because there was no limit.

### Step 3: chat history
- The website sends `history`, but `ChatRequest` has no such field, so it is ignored.
- The website never sends `session_id`, so each message starts a new session.
- The backend loads the oldest 10 messages, not the newest 10.
- The current message is saved before history is loaded, so it appears twice in the prompt.

### Step 4: database search
- `_research_database_sync` looks for the full sentence inside the product name only.
- Product names containing the exact text, out of 7,500:

| Search | Matches |
|---|---|
| `black jacket` | 0 |
| `show me jackets` | 0 |
| `jacket` | 435 |

- There are 15 categories with 500 products each. Many names are only image file codes, and only 423 names contain a common colour word.
- The Render image does not install torch by default, so vector search cannot load and this fallback does all the searching.
- `_catalog_text_search` in `chat_service.py` already searches by keyword and category, so it is a good starting point. The retry now uses it, but it has two weak points:
  - It takes 500 unsorted rows before scoring, so good matches can be missed.
  - It keeps filler words, and matches inside words: "for" matches "Formal", "sell" matches "Russell".

### Step 6: tests
- `backend/.gitignore` ignores `test_*.py` and `evaluate_*.py`. Tests need to go in a root `tests/` folder, or that rule must change.

### Not in the original list
- On the live branch, `backend/embeddings.py` has `import logger`. No such module exists in the project, so the file fails to load even when torch is installed.

## Before merging

1. Finish steps 3 and 4.
2. Test with real Gemini replies and the Docker build.

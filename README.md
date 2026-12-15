# reviewbot 🤖

A multi-agent AI code reviewer for GitHub pull requests. Four agents work together:
one prepares the diff, two specialists review it in parallel, and one merges their
findings into a single review with inline comments on the exact lines.

**What it is:** a GitHub App (FastAPI, PostgreSQL, a job queue) that reviews every pull request,
a React dashboard where you rate each finding, and an evaluation set that measures it.

**Results** on 23 planted bugs plus 3 clean pull requests ([details](#evaluation-phase-3)):

| | Bugs caught | False positives on clean code |
|---|---|---|
| Ruff alone (no AI) | 7 / 23 | 0 |
| One AI reviewer | 21 / 23 | 4 |
| Specialist team | 22 / 23 | 4 |
| Specialist team + Ruff hints | 22 / 23 | 1 |

```
                ┌──────────────────────┐
  PR diff ───►  │  1. Analyzer          │  filters noise, chunks files, adds line numbers,
                │  (deterministic)      │  routes chunks to the right reviewers
                └─────────┬────────────┘
                ┌─────────┴─────────┐        run concurrently (asyncio.gather)
                ▼                   ▼
   ┌───────────────────┐ ┌───────────────────┐
   │ 2. Security       │ │ 3. Style / perf   │  each returns structured JSON findings
   │    reviewer (LLM) │ │    reviewer (LLM) │
   └─────────┬─────────┘ └─────────┬─────────┘
             └─────────┬───────────┘
                       ▼
             ┌───────────────────┐
             │ 4. Summarizer     │  filter → dedupe → rank → validate line numbers
             │                   │  → LLM overview → post to GitHub
             └───────────────────┘
```

## Quick start

```bash
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
cp .env.example .env

# Works right away, offline, no API key (pattern-based "mock" model):
reviewbot review --diff-file tests/fixtures/sample.diff

# Review a real PR (public repos work without a token):
reviewbot review https://github.com/OWNER/REPO/pull/123

# Review your own branch before opening a PR:
git diff main | reviewbot review --diff-file -

# Post the review on the PR (needs GITHUB_TOKEN in .env):
reviewbot review OWNER/REPO#123 --post

pytest -q
```

### Use a real model

Edit `.env` and pick a provider. Any OpenAI-compatible API works, so switching is a config change:

| Provider | Cost | Notes |
|---|---|---|
| Ollama | free, local | Your code never leaves your machine. Needs a decent computer. |
| Groq | free tier | Fast. Rate limited, so keep `LLM_MAX_CONCURRENCY` low. |
| Gemini | free tier | Free-tier data may be used for training: don't send private code. |

### Run it on every PR automatically

`.github/workflows/reviewbot.yml` reviews each PR and posts comments. Add `LLM_API_KEY` as a
repo secret and `LLM_BASE_URL` / `LLM_MODEL` as repo variables. Without them it runs in mock mode.
(The workflow installs the bot from the PR's own code, which is fine for your own repos.
For a public repo that accepts outside PRs, pin it to a released version instead.)

## Run it as a GitHub App (Phase 1)

As a GitHub App, reviewbot is a service: anyone can install it on their repos, and GitHub
calls your server whenever a PR is opened or updated. No workflow file needed per repo.

```
GitHub ──webhook──► FastAPI (/webhooks/github) ──► PostgreSQL (review row, status=queued)
                          │ verify HMAC signature           │
                          │ reply 202 in milliseconds       ▼
                          └──────────────────────────► Redis queue ──► arq worker
                                                                         │ installation token
                                                                         │ fetch diff + config
                                                                         │ run the 4 agents
                                                                         ▼
                                                             post review ─► GitHub, save findings
```

### 1. Install the server extras

```powershell
.venv\Scripts\activate
pip install -e ".[dev]"
```

### 2. Get a webhook URL for development (smee.io)

GitHub can't reach `localhost`, so smee.io forwards webhooks to your computer.

1. Open https://smee.io and click **Start a new channel**. Copy the URL (`https://smee.io/xxxx`).
2. Install the forwarder (needs Node.js): `npm install -g smee-client`

### 3. Create the GitHub App

GitHub → **Settings** → **Developer settings** → **GitHub Apps** → **New GitHub App**

| Field | Value |
|---|---|
| GitHub App name | anything unique, e.g. `reviewbot-yourname` |
| Homepage URL | your repo URL |
| Webhook → Active | ✅ |
| Webhook URL | your smee URL |
| Webhook secret | a long random string: `python -c "import secrets; print(secrets.token_hex(32))"` |
| Repository permissions | **Pull requests: Read and write**, **Contents: Read-only** (Metadata: Read-only is automatic) |
| Subscribe to events | ✅ **Pull request** |
| Where can this app be installed? | Only on this account (for now) |

Click **Create GitHub App**, then on the app's page:
1. Note the **App ID** near the top.
2. Scroll down → **Generate a private key**. A `.pem` file downloads. Move it to this
   project's `secrets\` folder and rename it `github-app.pem` (the folder is git-ignored).
3. Left menu → **Install App** → install it on your `reviewbot` repo (or any repos).

### 4. Fill in `.env`

```
GITHUB_APP_ID=123456
GITHUB_APP_PRIVATE_KEY_PATH=secrets/github-app.pem
GITHUB_WEBHOOK_SECRET=the-same-random-string
DATABASE_URL=sqlite+aiosqlite:///./reviewbot.db
QUEUE_BACKEND=inline
```

Check everything with:

```powershell
reviewbot app-check
```

### 5a. Run it without Docker (simplest, good for development)

SQLite database, and reviews run inside the web server (no Redis needed). Two terminals:

```powershell
# terminal 1 - create the database tables, then start the server
alembic upgrade head
uvicorn reviewbot.server.api:app --reload

# terminal 2 - forward webhooks from GitHub to your server
smee -u https://smee.io/xxxx -t http://localhost:8000/webhooks/github
```

Open a PR on a repo where the app is installed. Terminal 1 shows the webhook arrive, and the
review appears on the PR a little later. API docs: http://localhost:8000/docs ·
health: http://localhost:8000/health

### 5b. Run the full stack with Docker (PostgreSQL + Redis + worker)

Install [Docker Desktop](https://www.docker.com/products/docker-desktop/), then:

```powershell
docker compose up --build
smee -u https://smee.io/xxxx -t http://localhost:8000/webhooks/github   # second terminal
```

Compose starts PostgreSQL, Redis, runs the migrations, then starts the API and the worker.
If you use Ollama, set `LLM_BASE_URL=http://host.docker.internal:11434/v1` in `.env`.

### What the server handles

| Situation | What happens |
|---|---|
| Forged / unsigned request | `401`, nothing stored |
| `installation` / `installation_repositories` events | installations and repos saved, removed ones deleted |
| PR opened, new commits pushed, reopened, marked ready | review row queued, job enqueued, `202` returned at once |
| Same webhook delivered twice, or reopened with no new commits | `duplicate` - unique constraint on (repo, PR, commit) |
| Draft PR, closed PR, disabled repo | ignored |
| New commit pushed before the old one was reviewed | old review marked `superseded`, nothing posted |
| GitHub 5xx / network error / LLM outage | retried up to 3 times with back-off |
| Other errors (e.g. 404) | review marked `failed` with the error message |
| Huge diff, or only docs/lockfiles changed | `skipped` |
| Worker crashes after posting | the GitHub review id is saved first, so a retry never double-posts |

### Database

`installations ─< repositories ─< reviews ─< findings`. After changing `reviewbot/server/db.py`:

```powershell
alembic revision --autogenerate -m "describe the change"
alembic upgrade head
```

A test fails if the models and migrations ever drift apart.

## Dashboard (Phase 2)

![Review page](docs/screenshots/review.png)

A web dashboard served by the same FastAPI server. Sign in with GitHub to see every review, rate each
finding 👍 or 👎, see which reviewer is actually useful, retry failed reviews, and change a repository's
settings. *(Screenshots use demo data from `scripts/seed_demo_data.py`.)*

| Overview | Repository insights |
|---|---|
| ![Overview](docs/screenshots/overview.png) | ![Insights](docs/screenshots/insights.png) |

### Set it up

1. **Turn on "Sign in with GitHub" for your App.** GitHub → Settings → Developer settings → GitHub Apps →
   your App → **Edit**. On the **General** page:
   - **Callback URL:** `http://localhost:8000/auth/callback`
   - Copy the **Client ID**, and click **Generate a new client secret** and copy it.
   - Save changes.
2. **Add to `.env`:**
   ```
   GITHUB_CLIENT_ID=Iv23li...
   GITHUB_CLIENT_SECRET=...
   SESSION_SECRET=<python -c "import secrets; print(secrets.token_hex(32))">
   PUBLIC_URL=http://localhost:8000
   AUTH_MODE=github
   ```
3. **Update the database and build the dashboard** (needs Node.js 20+):
   ```powershell
   .venv\Scripts\activate
   pip install -e ".[dev]"
   alembic upgrade head
   cd dashboard
   npm install
   npm run build
   cd ..
   ```
4. **Start the server** as before (`uvicorn reviewbot.server.api:app --reload`) and open
   **http://localhost:8000**.

**Try it with demo data, no GitHub needed:**
```powershell
python scripts/seed_demo_data.py --database sqlite+aiosqlite:///./demo.db
$env:DATABASE_URL="sqlite+aiosqlite:///./demo.db"; $env:AUTH_MODE="dev"
uvicorn reviewbot.server.api:app --port 8001
```
Then open http://localhost:8001. `AUTH_MODE=dev` has no login at all, so only use it on your own computer.

### How it works

- **Login:** the App's own user authorization (OAuth). After GitHub sends the user back, the server
  swaps the code for a user token, reads who they are and which installations *of this App* they can
  access, and stores that in a signed cookie. The user token is never stored. A random `state`
  value in a short-lived cookie stops login CSRF.
- **Access control:** every query is filtered to the user's installations, so you can't see a repo,
  review or finding, or change feedback or settings, outside them (they come back as 404).
- **CSRF:** every change requires an `X-Requested-With: reviewbot` header, which another website can't
  add to a cross-site request, and cookies are `HttpOnly` + `SameSite=Lax` (+ `Secure` on https).
- **API:** typed with Pydantic, so http://localhost:8000/docs documents every endpoint:
  `/api/me`, `/api/repos`, `/api/repos/{id}`, `PUT /api/repos/{id}/settings`,
  `/api/repos/{id}/reviews`, `/api/reviews/{id}`, `POST /api/reviews/{id}/retry`,
  `POST /api/findings/{id}/feedback`, `/api/stats`.
- **Frontend:** React + TypeScript + Vite, TanStack Query (caching, polling while a review runs,
  optimistic 👍/👎 that rolls back on error), React Router, Tailwind CSS, Recharts. Built files are
  served by FastAPI, with client-side routes falling back to `index.html`.
- **Design:** severity always has a word and a shape (◆ ▲ ● ○), never color alone; the chart colors are a
  pair checked for color-blind safety; works on phones; keyboard focus is visible; motion respects
  "reduce motion".

## Static analysis hints (Phase 3)

Before the AI reviewers run, **Ruff** checks the changed Python files: pyflakes errors, bug patterns
(`B`), Bandit's security rules (`S`) and blocking calls in async code (`ASYNC`). Its results go into
the reviewers' prompts as hints to verify - each to the right reviewer (security rules to the
security agent, the rest to style) - not straight onto the PR. The model decides which are real, so a
linter's false alarms don't become comments, and the model still looks for what linters can't see.

- Needs whole files, not diff fragments: the App fetches them from GitHub at the PR's commit; the CLI
  reads them from your checkout (`git diff main | reviewbot review --diff-file -`).
- Fake secrets and `assert`s in test files aren't passed on.
- `STATIC_TOOLS=ruff,semgrep` adds Semgrep (many languages) if it's installed. Semgrep doesn't run
  natively on Windows; use it in Docker or on the server.
- Turn it off per repo with `static_analysis: false` in `.reviewbot.yml`, or per run with `--no-tools`.

## Deploy it (Phase 3)

The whole App - webhooks, reviews and dashboard - runs as **one free Render web service**, with the
database on **Neon** (free, no card). No Redis or worker: reviews run inside the web service.

**Free-tier behaviour to know about:** Render puts the service to sleep after 15 minutes without
traffic, and waking takes about a minute. A webhook that arrives while it's asleep can time out on
GitHub's side. That's handled: on every start the server asks GitHub for open pull requests and
reviews any new commit it missed, and re-runs reviews a restart interrupted. The dashboard also has a
**Check for missed pull requests** button.

### 1. Database: Neon
1. Sign up at **neon.com** and create a project (any region near you).
2. On the project dashboard click **Connect** and copy the connection string
   (`postgresql://...?sslmode=require&channel_binding=require`). Paste it as-is: the server converts
   the SSL settings for its database driver and checks the certificate.

### 2. Server: Render
1. Merge this branch into `main` and push.
2. Sign up at **render.com** with your GitHub account.
3. **New** → **Blueprint** → choose your `reviewbot` repository. Render reads `render.yaml` and asks for:

   | Setting | Value |
   |---|---|
   | `DATABASE_URL` | the Neon connection string |
   | `PUBLIC_URL` | `https://reviewbot.onrender.com` for now - you'll correct it in step 5 |
   | `GITHUB_APP_ID` | from your App's settings |
   | `GITHUB_APP_PRIVATE_KEY` | open `secrets\github-app.pem` in Notepad and paste **all** of it, including the `BEGIN`/`END` lines |
   | `GITHUB_WEBHOOK_SECRET` | same as in your `.env` |
   | `GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET` | same as in your `.env` |
   | `LLM_API_KEY` | your Groq key |

4. Click **Apply**. The first build takes several minutes (it builds the dashboard too). The database
   tables are created automatically on start.
5. Copy the service's address from the top of its Render page (for example
   `https://reviewbot-x1y2.onrender.com`). In **Environment**, set `PUBLIC_URL` to exactly that
   address, and save (Render redeploys).
6. Open `https://<your-address>/health`. You should see `{"status":"ok",...}`.

### 3. Point your GitHub App at the server
GitHub → Settings → Developer settings → GitHub Apps → your App → **Edit**:
- **Webhook URL:** `https://<your-address>/webhooks/github`
- **Callback URL:** add `https://<your-address>/auth/callback` (keep the localhost one too: an App
  can have several, so local development keeps working)
- Save changes.

Now open a pull request: the review appears without your laptop running. Open
`https://<your-address>` and sign in with GitHub to see the dashboard.

**If a review doesn't appear:** the service may have been asleep. Wait a minute and open the
dashboard (which wakes it); the startup catch-up reviews the PR. The App's **Advanced** →
**Recent Deliveries** page shows what GitHub sent.

## CLI options

| Flag | What it does |
|---|---|
| `--post` | Post the review on the PR |
| `--single` | Use one generalist agent instead of the team (baseline for evaluation) |
| `--json out.json` | Save every finding, stats and timings (for evaluation) |
| `--markdown out.md` | Save the review body |
| `--config path` | Use a specific `.reviewbot.yml` (default: the PR's own, then `./`) |
| `--fail-on high` | Exit 1 if there's a finding at that severity or above (CI gate) |
| `--provider mock` | Force offline mode |

Other commands: `reviewbot app-check` checks your GitHub App ID, private key, permissions and installations.

## Design decisions

- **Analyzer is deterministic.** Filtering and chunking don't need an LLM, so they're fast, free and unit-tested.
- **Line numbers are rendered into the prompt** (`L42 + code`) so the model can cite exact lines, and the
  Summarizer **checks every line against the diff** before posting. Findings on lines GitHub won't accept
  move to the summary instead of breaking the review. If GitHub still rejects a comment, the review is
  re-posted without inline comments.
- **Specialists run in parallel**, and a semaphore in the LLM client caps concurrent calls to stay under
  free-tier rate limits.
- **Built for free-tier limits.** Groq's free tier allows about 100 requests and 200K tokens a day and 8K
  tokens a minute. Small files share one AI call (`max_files_per_call`, default 8) and chunks stay under
  `max_chars_per_chunk`, which cut a real 133-file PR from 258 calls to 72. Per-minute limits are waited
  out using the provider's `retry-after`; when a daily limit runs out the client stops calling at once.
- **Honest about gaps.** If some AI calls fail, the review says which files were not reviewed, and the
  dashboard offers **Review again**. If none succeed, nothing is posted and the review is marked failed,
  so a PR never gets a "no issues" review that didn't happen.
- **Structured output with validation.** Model output is parsed with Pydantic; malformed JSON gets one
  repair attempt; one failing chunk never fails the whole review.
- **Noise control** is configurable per repo in `.reviewbot.yml` (severity, confidence, max comments, ignored files).
- **Webhooks answer in milliseconds.** The handler only verifies, stores and enqueues; the slow work runs in
  a worker, because GitHub gives up on deliveries that take longer than about 10 seconds.
- **Idempotent by design.** A unique constraint on (repo, PR, commit) absorbs duplicate deliveries; jobs are
  enqueued with a fixed id; finished jobs are no-ops when re-run; the GitHub review id is stored before results
  so a crash can't cause a double post.
- **Prompts written against false positives.** Reviewers are told they only see part of each file (so
  never claim a missing import), which inputs are trusted (env vars, settings) vs untrusted (requests,
  webhooks, function parameters), and that test files use fake secrets on purpose. Each finding must
  name a concrete trigger.
- **Line snapping.** Reviewers quote the code they mean; if the model's line number is off, the finding
  moves to the nearest added line (within 5) that contains that code.
- **Transient vs permanent failures.** 5xx, rate limits and network errors are retried with back-off;
  anything else fails fast with the error saved on the review.

## Project layout

```
reviewbot/
  agents/analyzer.py     # agent 1
  agents/reviewers.py    # agents 2 & 3 (+ single-agent baseline) and their prompts
  agents/summarizer.py   # agent 4 + markdown rendering
  pipeline.py            # orchestration and timings
  static_analysis.py     # Ruff (and optional Semgrep) hints for the reviewers
  llm.py                 # provider-agnostic LLM client + offline mock
  github_client.py       # fetch PR diff, post review
  diff_parser.py         # unified diff -> files/hunks/line numbers
  cli.py
  server/
    api.py               # FastAPI app: /webhooks/github, /health
    webhooks.py          # signature check, event handling, idempotent queueing
    jobs.py              # the review job (fetch -> agents -> post -> save), retries
    queue.py             # Redis (arq) queue and the no-Redis inline queue
    worker.py            # arq worker process
    github_app.py        # App JWT + cached installation tokens
    db.py                # SQLAlchemy models
    settings.py
    catchup.py           # after sleep/restart: review missed PRs, re-run unfinished reviews
    auth.py              # Sign in with GitHub, signed session cookies, CSRF check
    dashboard_api.py     # /api/... endpoints for the dashboard
dashboard/               # React + TypeScript frontend (see dashboard/README.md)
scripts/seed_demo_data.py  # fills a separate database with demo reviews
evaluation/              # planted-bug test set, runner (python -m evaluation.run), scoring, results
render.yaml              # one-click Render deployment (Blueprint)
migrations/              # Alembic database migrations
docker-compose.yml       # postgres + redis + migrate + api + worker
tests/                   # pytest suite, runs offline (SQLite, fake GitHub, mock LLM)
```

## Roadmap

- [x] **Week 1-2:** CLI, four agents, parallel review, structured output, post to GitHub, GitHub Action
- [x] **Week 3:** GitHub App: FastAPI webhook server (HMAC signature check), Redis/arq job queue,
      PostgreSQL + Alembic, idempotency, superseded commits, retries, Docker Compose.
- [x] **Week 4:** Dashboard: Sign in with GitHub, review history, findings with 👍/👎, usefulness per
      reviewer, per-repo settings, retry failed reviews.
- [x] **Week 5:** Evaluation set with 23 planted bugs and 3 clean cases, scoring and reports; Ruff hints
      for the reviewers; deployment to Render + Neon with catch-up for missed webhooks.

## Evaluation (Phase 3)

`evaluation/` holds a fixed test set: **9 small pull requests** with an answer key.
Six contain **23 planted bugs** (15 security, 5 logic, 3 performance; Python and TypeScript),
written as realistic code with no hint comments. Three are **clean**: no bugs, but full of
things reviewers wrongly flag - settings from environment variables, fake secrets in tests,
local-dev passwords in `docker-compose.yml`, a correct `await session.delete(...)`.

```powershell
python -m evaluation.run --name my-run                      # all modes, once
python -m evaluation.run --name my-run --repeats 3          # LLMs vary: average 3 runs
python -m evaluation.report --name my-run                   # rebuild the report
```

| Mode | What it is |
|---|---|
| `ruff` | Static analysis alone, no AI |
| `single` | One generalist AI reviewer (the baseline) |
| `multi` | The specialist team: security + style/performance + summarizer |
| `multi+tools` | The team, with Ruff's results in their prompts as hints |

**Scoring.** A finding catches a bug if it's in the same file and within 3 lines (or inside the
function, for function-level bugs like a missing permission check). Extra findings on a caught bug
count as duplicates, known minor issues listed in the answer key count as acceptable, and everything
else - including anything at all on the clean cases - is a false positive. Results are saved per
case as they finish, so a run can be stopped and resumed when a free tier's limit runs out.

### Results

One run of each mode, Groq `openai/gpt-oss-120b`, 14 December 2026. Full report:
[`evaluation/results/groq-gpt-oss-120b/report.md`](evaluation/results/groq-gpt-oss-120b/report.md).

| Mode | Bugs caught | Recall | Precision | False positives | ...on clean code | Tokens | Time |
|---|---|---|---|---|---|---|---|
| `ruff` | 7 / 23 | 30% | 100% | 0 | 0 | 0 | 1 s |
| `single` | 21 / 23 | 91% | 81% | 5 | 4 | 29,932 | 3.0 min |
| `multi` | 22 / 23 | 96% | 79% | 6 | 4 | 48,882 | 5.6 min |
| `multi+tools` | 22 / 23 | 96% | 81% | 5 | 1 | 49,257 | 5.5 min |

| Recall by kind | logic (5) | performance (3) | security (15) |
|---|---|---|---|
| `ruff` | 20% | 33% | 33% |
| `single` | 100% | 100% | 87% |
| `multi` | 100% | 100% | 93% |
| `multi+tools` | 100% | 100% | 93% |

**What this shows**

- **A linter alone isn't enough:** Ruff found 7 of 23 bugs, all pattern-level (`shell=True`,
  `yaml.load`, `verify=False`, a hardcoded secret). It found none of the logic bugs that need
  understanding: the inverted coupon check, the off-by-one, the missing `await` on `bcrypt.compare`
  that lets any password log in, or the missing permission checks.
- **A strong model is already a good single reviewer:** 21 of 23. The specialist team found one more
  bug (logging the full payment payload) at about 1.6x the tokens and twice the time. With a single
  run, one bug is within normal run-to-run variation, so this needs repeated runs before calling it
  a real difference.
- **Ruff hints mostly helped with noise, not recall:** the AI already found everything Ruff found. With
  the hints, false alarms on the clean pull requests dropped from 4 to 1 in this run. Again one run,
  so treat it as a promising signal, not a result.
- **Every mode missed** the timing-unsafe signature comparison (`expected == signature`).
- **Remaining false positives** are the same kinds seen on real code: local-dev passwords in
  `docker-compose.yml`, claiming `await session.delete(...)` is wrong (it's correct for
  `AsyncSession`), and speculative edge cases.

**Next steps:** `--repeats 3` to measure variance; then tune the prompts against these false
positives, and check the tuned prompts on new cases they weren't tuned on, so the score isn't
fitted to this test set.

### Earlier, informal results

Before the test set existed (Groq `openai/gpt-oss-120b`, one run each):

| Input | Prompts | Bugs caught | Findings | Real issues | Noise |
|---|---|---|---|---|---|
| `demo/bad_code.py` (14 planted bugs) | v1 | 13 / 14 | 13 | 13 | 0 |
| `demo/bad_code.py` (14 planted bugs) | v2 (tuned) | 13 / 14 | 16 | 15 | 1 |
| Phase 1 server code (12 files, real code) | v1 | - | 26 | ~3 | ~23 |
| Phase 1 server code (12 files, real code) | v2 (tuned) | - | 15 | ~4 | ~11 |

v1 was great on planted bugs but mostly noise on real code. v2 added rules for what the model can't
see, what counts as trusted input, and how to treat test files: noise roughly halved with the same
recall. That gap - great on planted bugs, noisy on real code - is why the test set includes clean
cases.

# Student Project Progress Tracker — Technical Explanation

**Students:** Abdul Wasay (`UW-24-CS-BS-112`) & Saad Ahmed (`UW-24-CS-BS-076`)  
**Course:** CS-371L Web Application Development (BSCS-5B)  
**Department:** Department of Computer Science, University of Wah  
**Assessment:** Mids Lab Sessional — Paper E

---

## 1. Overview

The **Student Project Progress Tracker** is a Django web application that helps instructors and teams monitor university project progress using live commit activity from the public **GitHub REST API**. Instead of relying on self-reported status updates, the app validates repositories, calculates team member contribution shares, flags stalled projects, evaluates milestone checkpoints, and enforces submission rules directly from real GitHub commit history.

The application uses **function-based views**, standard Django models and `ModelForm` validation, SQLite, Django's messages and cache frameworks, and a clean Bootstrap 5.3 interface with four main pages:

1. **Dashboard (`/`):** Displays summary counters (Total, Active, Stalled, Checkpoints Due in 3 Days), a highlighted **"Check this first"** card pointing to the stalled active project with the nearest deadline, a **Stalled Projects** list, an upcoming **Checkpoints Due in 3 Days** table, and an **All Projects** table with 7-day commit counts, last commit dates, and per-member contribution share bars.
2. **Students (`/students/`):** Lets the user register students (name, roll number, GitHub username) and lists every student alongside a direct GitHub profile link and their current active project (if any).
3. **Create Project (`/projects/new/`):** Creates a project, 2–3 team memberships with roles, and 1–3 ordered checkpoints in a single atomic database transaction after running all validation rules and checking GitHub visibility.
4. **Project Detail (`/projects/<id>/`):** Shows repository activity stats, `"GitHub data as of HH:MM"`, per-member commit counts and percentage shares (plus an **Unmatched commits** row), checkpoint evaluation rows, a submission readiness checklist, the latest 10 commits, a **Refresh from GitHub** button, and a **Mark as Submitted** button.

---

## 2. API Usage and Caching

All GitHub communication is isolated in `tracker/github_api.py` using `requests` with a 10-second timeout (`REQUEST_TIMEOUT = 10`) and base URL constant `GITHUB_API_BASE = 'https://api.github.com'`.

### Endpoints and Fields Read

- **Repository metadata:** `GET https://api.github.com/repos/{owner}/{repo}`
  - Used during project creation (`check_repo_public`) to verify the repository exists and check the `private` boolean field.
- **Commit history:** `GET https://api.github.com/repos/{owner}/{repo}/commits?per_page=100&page=N`
  - Reads `sha`, `commit.author.date` (parsed into a timezone-aware datetime via `django.utils.dateparse.parse_datetime`), the first line of `commit.message`, and `author.login` (lowercased).
  - Because GitHub returns `author: null` when a commit email is not linked to a GitHub account, the parser reads `(item.get('author') or {}).get('login')` safely and stores `None` rather than raising an error.
  - **300-commit cap:** Pagination fetches up to `MAX_PAGES = 3` pages of `PER_PAGE = 100` commits (300 commits maximum) and stops early as soon as a page returns fewer than 100 items.

### Headers and Optional Token

Every request sends:
- `Accept: application/vnd.github+json`
- `User-Agent: UW-CS371-Project-Tracker`
- `Authorization: Bearer <token>` **only** if `GITHUB_TOKEN` in `.env` is non-empty.

`tracker_project/settings.py` loads `.env` using `python-dotenv`. Without a token, GitHub allows **60 requests/hour per IP address**; with a personal access token, the limit rises to **5,000 requests/hour**. `.env` is listed in `.gitignore` so credentials are never committed, while `.env.example` provides a safe empty template.

### 10-Minute Caching and Manual Refresh

To avoid exhausting the 60 requests/hour unauthenticated rate limit and to keep repeated page loads instant, `settings.py` configures Django's `LocMemCache` explicitly and `github_api.py` caches successful responses for **10 minutes (`CACHE_SECONDS = 600`)**:

- Cache keys are built from the **lowercased** `owner/repo` string:
  - `gh:repo:<owner/repo>`
  - `gh:commits:<owner/repo>`
- Each cached entry stores `{'data': ..., 'fetched_at': timezone.now()}` so `get_fetched_at()` can display `"GitHub data as of HH:MM"` in local time (`Asia/Karachi`).
- **What is cached:** Only successful results — including an empty commit list `[]` returned for HTTP `409` (empty repository).
- **What is never cached:** Any API failure (`404`, `401`, rate limits, network failures, or unexpected HTTP errors).
- **Refresh button:** `POST /projects/<id>/refresh/` calls `clear_repo_cache(project.repo_full_name)` to delete both cache keys for that repository and redirects back to the detail page so fresh GitHub data is fetched immediately.

### Error Handling & "No Status Changes on Failure"

`GitHubAPIError` carries clear, user-friendly messages for every failure mode:
- **Network / timeout (`requests.RequestException`):** `"Could not reach GitHub. Please check your internet connection."`
- **404 Not Found:** `get_repo_info` returns `None` (`"Repository not found on GitHub."`); `get_commits` raises `GitHubAPIError`.
- **Private repository:** `check_repo_public` rejects any repository where `private` is `True`.
- **401 Unauthorized:** `"GitHub token is invalid or expired. Update GITHUB_TOKEN in .env (or remove it to use the free limit)."`
- **Rate limit (HTTP `429`, or `403` with `X-RateLimit-Remaining == "0"`):** Converts the `X-RateLimit-Reset` Unix timestamp to local `HH:MM` (`Asia/Karachi`) and tells the user when to retry.
- **409 Conflict (empty repo):** Treated gracefully as `[]` commits.
- **Unexpected status:** Reports `"GitHub returned an unexpected error (status N)."`.

**Global safety rule:** Whenever `GitHubAPIError` occurs, the app displays an error or warning alert, renders any available database information, marks unknown projects as **not stalled**, and **never modifies `Project.status` or `Checkpoint.is_passed`**.

---

## 3. Submission Rules

Submitting an active project (`POST /projects/<id>/submit/`) is governed by `services.check_submission()` and requires **all three mandatory conditions** to pass:

1. **Minimum commit volume:** The repository has **at least 10 commits**.
2. **Every member participated:** Every team member has **at least 1 commit** (otherwise all members with 0 commits are listed in the error message).
3. **Balanced contribution:** **No single member has more than 80%** of total commits. Exactly **80.0% is allowed**; anyone exceeding 80% is listed with their percentage.

If the project is not `active`, if the GitHub API fails, or if any of the three conditions fails, the view displays error messages and leaves `Project.status` unchanged.

### Submitted vs. Late and End-of-Day Deadlines

All dates represent the **end of that calendar day** in `Asia/Karachi`. Helper `services.end_of_day(d)` constructs an aware datetime for `d` at `23:59:59` in the active Django time zone.

Once all three submission rules pass:
- If `last_commit_date > end_of_day(project.deadline)`, the project status becomes **`late`** and a warning message is displayed.
- Otherwise (`last_commit_date <= end_of_day(project.deadline)`), the project status becomes **`submitted`** and a success message is displayed.

---

## 4. Contribution Share Logic

Calculated by `services.contribution_shares(project, commits)`:

- **Denominator (`total`):** Every fetched commit (`len(commits)`), including commits with `author: null` or commits authored by GitHub accounts outside the project team.
- **Case-insensitive matching:** Each member's `count` is the number of commits where `commit['login'] == member.github_username.lower()`.
- **Formula and rounding:**
  - `percent = round(count / total * 100, 1)` when `total > 0`, else `0`.
- **Exact 80% boundary check:** Over-limit flagging uses integer multiplication (`count * 100 > total * 80`) so an exact 80% share (e.g., 8 of 10 commits) is never falsely rejected by floating-point precision.
- **Unmatched commits:** `unmatched_count = total - sum(member counts)` with `unmatched_percent = round(unmatched_count / total * 100, 1)` (or `0`), displayed as a dedicated final row in the Project Detail members table so all percentages account transparently for the full commit history.

---

## 5. Checkpoint Validation

Evaluated by `services.evaluate_checkpoints(project, commits)` with checkpoints ordered chronologically by `due_date`:

- **Commit windows:**
  - **First checkpoint:** Counts all commits with `commit_date <= end_of_day(due_date)` (no lower bound — counts from the start of the repository).
  - **Subsequent checkpoints:** Counts commits strictly after the previous checkpoint's end-of-day and up to its own end-of-day: `end_of_day(prev_due_date) < commit_date <= end_of_day(due_date)`.
- **Pass rule:** `passed = count >= checkpoint.min_commits_required`.
- **Display status:**
  - **Passed:** `passed` is `True`.
  - **Pending:** `passed` is `False` and `due_date >= today` (local date).
  - **Failed:** `passed` is `False` and `due_date < today`.
- **Persistence:** `checkpoint.is_passed` is saved to SQLite **only** when GitHub commit data was fetched successfully and `is_passed` actually changed. Both the Dashboard (before building the "Checkpoints Due in 3 Days" list) and the Project Detail page refresh `is_passed` when commits are fetched.

---

## 6. Project Form Validation

`ProjectForm` in `tracker/forms.py` normalizes repository input (`https://github.com/owner/repo`, trailing `/`, and `.git` suffixes are converted cleanly to `owner/repo` and checked against `^[A-Za-z0-9-]+/[A-Za-z0-9._-]+$`) and runs five ordered validation stages inside `clean()`:

1. **Team size and leader:** 2 or 3 distinct students and **exactly one** `leader` (`role_3` is ignored unless `member_3` is selected).
2. **No double booking:** None of the selected students may already belong to another `active` project (students in `submitted` or `late` projects are allowed to join a new project).
3. **Case-insensitive unique repository:** `repo_full_name` must not already be registered in any project regardless of letter casing.
4. **Dates and checkpoints:** The project deadline must be today or later (`Asia/Karachi`); every checkpoint due date must be strictly before the deadline; each checkpoint must be strictly later than the previous one; optional checkpoint rows (2 and 3) must be either completely filled or completely empty, with minimum commits >= 1.
5. **Public GitHub repository check (deferred):** Only runs if steps 1–4 all succeeded (saving GitHub API quota). Calls `check_repo_public()` — rejects missing or private repos on the `repo_full_name` field, and shows a non-field error without creating the project if `GitHubAPIError` occurs.

On valid submission, the view wraps creating the `Project`, `Membership` records, and `Checkpoint` records inside `transaction.atomic()` so partial saves can never occur.

---

## 7. Design Decisions and Assumptions

- **Function-based views only:** All six endpoints use plain Django function-based views (`@require_POST` on state-mutating actions `project_submit` and `project_refresh`, plus Post/Redirect/Get after successful POSTs).
- **Active-only operational focus:** Only `active` projects appear in the Dashboard's **Stalled Projects** list, **Checkpoints Due in 3 Days** table, and **"Check this first"** priority card; similarly, students become eligible for new projects once their previous project is `submitted` or `late`.
- **Timezone consistency:** `TIME_ZONE = 'Asia/Karachi'` with `USE_TZ = True` ensures deadlines, due-soon 3-day windows, rate-limit reset times, and cache timestamps align with local campus time.
- **300-commit fetch cap:** Fetching up to 3 pages (300 commits) balances thorough student-project coverage with fast responses and low GitHub API usage.
- **Per-process `LocMemCache`:** Sufficient for a single-process lab Django app with zero external dependencies (such as Redis); restarting `runserver` naturally starts with a fresh cache.
- **Minimalist Bootstrap 5.3 UI:** Uses one custom CSS file (`tracker/static/tracker/css/style.css`) with restrained indigo-violet gradients on the navbar, primary buttons, status badges, progress bars, and background, plus semantic accessible markup and responsive stacking on mobile screens.
- **Global Python environment:** Built directly against the global Python 3.10 + Django 5.2 environment with SQLite and only the three allowed packages (`Django`, `requests`, `python-dotenv`).

---

## 8. How to Run

```powershell
# 1. Install dependencies globally
py -m pip install -r requirements.txt

# 2. (Optional) Create .env from .env.example and add a GitHub Personal Access Token
copy .env.example .env

# 3. Apply database migrations
py manage.py migrate

# 4. Start the development server
py manage.py runserver
```

Open `http://127.0.0.1:8000/` in your browser. To access Django Admin at `/admin/`, create an admin account with `py manage.py createsuperuser`.

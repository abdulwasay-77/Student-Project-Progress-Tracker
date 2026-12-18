# Student Project Progress Tracker

A Django web application for **CS-371L Web Application Development (Mids Lab Sessional — Paper E)** at the Department of Computer Science, University of Wah, built by **Abdul Wasay (`UW-24-CS-BS-112`)** and **Saad Ahmed (`UW-24-CS-BS-076`)**.

It tracks student group projects by validating public GitHub repositories through the **GitHub REST API** (with 10-minute caching), measuring team contribution shares, flagging stalled repositories, evaluating milestone checkpoints, and enforcing commit-based submission rules.

---

## Tech Stack

- **Backend:** Python 3, Django (function-based views), SQLite
- **External API:** GitHub REST API via `requests`, optional token via `python-dotenv`
- **Frontend:** Django Templates, Bootstrap 5.3 (CDN), Bootstrap Icons (CDN), Inter Font, custom gradient CSS

---

## Setup & Running (Windows, Global Python)

> No virtual environment is required.

1. **Install dependencies globally:**
   ```powershell
   py -m pip install -r requirements.txt
   ```

2. **Configure optional GitHub token (recommended):**
   Copy `.env.example` to `.env` and add a GitHub Personal Access Token as `GITHUB_TOKEN=...` to increase the GitHub API limit from 60 to 5,000 requests/hour. The application also works with no token.
   ```powershell
   copy .env.example .env
   ```

3. **Apply database migrations:**
   ```powershell
   py manage.py migrate
   ```

4. **Start the development server:**
   ```powershell
   py manage.py runserver
   ```

5. *(Optional)* **Create a superuser** if you want to inspect records in `/admin/`:
   ```powershell
   py manage.py createsuperuser
   ```

6. *(Optional)* **Run the automated test suite:**
   ```powershell
   py manage.py test
   ```

---

## Pages

| Page | URL | Description |
|---|---|---|
| **Dashboard** | `/` | Summary stats, "Check this first" stalled priority card, stalled projects, checkpoints due within 3 days, and all projects with 7-day commit activity and contribution share bars. |
| **Students** | `/students/` | Register students with validated GitHub usernames and view each student's active project. |
| **Create Project** | `/projects/new/` | Create a project with 2–3 team members (exactly one leader), 1–3 ordered checkpoints, and automatic public GitHub repository verification. |
| **Project Detail** | `/projects/<id>/` | Commit stats, cached fetch timestamp, member contributions (plus unmatched commits), checkpoint status table, submission readiness checklist, latest 10 commits, **Refresh from GitHub**, and **Mark as Submitted**. |

See [`EXPLANATION.md`](EXPLANATION.md) for detailed documentation of API caching, submission rules, contribution share calculations, checkpoint windows, and design decisions.

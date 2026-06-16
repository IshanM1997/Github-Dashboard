# 🐙 GitPulse — GitHub Activity Dashboard

An interactive dashboard that pulls GitHub data via the REST API, stores it in SQLite, and renders it with Plotly charts.

## Project Structure (3 folders, no sub-folders)

```
github_dashboard/
├── app.py               ← Flask backend — all REST API routes
├── db.py                ← SQLite layer — schema + all queries
├── github_fetcher.py    ← GitHub API client — pagination, rate limits
├── requirements.txt
├── README.md
├── static/
│   └── index.html       ← Full frontend — Plotly charts, interactive UI
└── data/
    └── github_dashboard.db   ← Auto-created SQLite database
```

## Quick Start

```bash
# 1. Install dependencies
pip install flask requests

# 2. (Recommended) Set a GitHub token for higher rate limits
export GITHUB_TOKEN=ghp_your_token_here   # Mac/Linux
set GITHUB_TOKEN=ghp_your_token_here      # Windows CMD

# 3. Run
python app.py

# 4. Open browser
http://localhost:8000
```

## GitHub Token (Optional but Recommended)

Without a token: 60 API requests/hour (unauthenticated limit)  
With a token:   5,000 requests/hour

Get one at: https://github.com/settings/tokens  
Permissions needed: `public_repo` (read-only is fine)

You can also paste the token directly into the UI — it's sent with each request and never stored on disk.

## What's Tracked

| Data | Details |
|------|---------|
| **Profile** | Name, bio, followers, location, join date |
| **Repositories** | Stars, forks, language, size, last pushed |
| **Commits** | Up to 50 commits × 8 most-active repos |
| **Pull Requests** | State, merge time, review comments, churn |
| **Issues** | State, close time, labels, comment count |
| **Languages** | Bytes of code per language per repo |

## Dashboard Sections

- **Overview** — KPI cards, monthly commit bar, PR/issue status donuts, commit heatmap, language donut, work-hour radar, merge-time histogram
- **Commits** — Calendar heatmap, code churn chart, recent commits table
- **Pull Requests** — Monthly PR bar, PR size scatter, full PR table
- **Issues** — Open vs closed timeline, close-rate by repo, issue table
- **Repositories** — Card grid sortable by stars / forks / updated
- **Languages** — Pie chart, horizontal bar, stacked language bar, detail table

## API Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/api/profiles` | List all tracked profiles |
| GET | `/api/profiles/:login` | Get one profile |
| DELETE | `/api/profiles/:login` | Remove profile + all data |
| POST | `/api/fetch` | Start background data fetch |
| GET | `/api/fetch/status/:login` | Poll fetch progress |
| GET | `/api/dashboard/:login` | Full dashboard payload |
| GET | `/api/repos/:login` | Repositories |
| GET | `/api/commits/:login` | Commits |
| GET | `/api/prs/:login` | Pull requests |
| GET | `/api/issues/:login` | Issues |
| GET | `/api/languages/:login` | Language stats |
| GET | `/api/summary/:login` | Aggregated stats |

## VS Code Setup

```bash
# In VS Code terminal:
python -m venv venv
venv\Scripts\activate        # Windows
source venv/bin/activate     # Mac/Linux

pip install flask requests
python app.py
```
Open http://localhost:8000, type a GitHub username, click Fetch.

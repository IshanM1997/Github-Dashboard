"""
app.py — GitHub Activity Dashboard
===================================
Flask backend exposing a clean REST API (FastAPI-style).
All data is persisted in SQLite via db.py.
GitHub data is fetched via github_fetcher.py in a background thread.

Run:
    pip install flask requests
    python app.py
    Open http://localhost:8000
"""

import json
import threading
import os
from datetime import datetime
from flask import Flask, request, jsonify, send_from_directory
from flask import make_response

import db
import github_fetcher as gf

# ── Init ───────────────────────────────────────────────────────────────────────
app = Flask(__name__, static_folder="static", static_url_path="/static")
db.init_db()

# Track background jobs: login -> {"status","message","started_at"}
_jobs: dict = {}
_jobs_lock  = threading.Lock()

GITHUB_TOKEN = os.environ.get("GITHUB_TOKEN", "")


# ── CORS ───────────────────────────────────────────────────────────────────────
@app.after_request
def cors(r):
    r.headers["Access-Control-Allow-Origin"]  = "*"
    r.headers["Access-Control-Allow-Headers"] = "Content-Type"
    r.headers["Access-Control-Allow-Methods"] = "GET,POST,DELETE,OPTIONS"
    return r

@app.route("/api/<path:p>", methods=["OPTIONS"])
def opt(p): return make_response("", 204)

# ── Serve frontend ─────────────────────────────────────────────────────────────
@app.route("/")
def index():
    return send_from_directory("static", "index.html")


# ══════════════════════════════════════════════════════════════════════════════
#  PROFILES
# ══════════════════════════════════════════════════════════════════════════════
@app.route("/api/profiles", methods=["GET"])
def list_profiles():
    return jsonify(db.get_profiles())


@app.route("/api/profiles/<login>", methods=["GET"])
def get_profile(login):
    p = db.get_profile(login)
    if not p:
        return jsonify({"error": f"Profile '{login}' not found"}), 404
    return jsonify(p)


@app.route("/api/profiles/<login>", methods=["DELETE"])
def delete_profile(login):
    db.delete_profile(login)
    return jsonify({"ok": True, "message": f"Deleted all data for {login}"})


# ══════════════════════════════════════════════════════════════════════════════
#  FETCH (background job)
# ══════════════════════════════════════════════════════════════════════════════
@app.route("/api/fetch", methods=["POST"])
def start_fetch():
    body  = request.get_json() or {}
    login = (body.get("login") or "").strip().lstrip("@")
    token = body.get("token") or GITHUB_TOKEN

    if not login:
        return jsonify({"error": "login is required"}), 400

    with _jobs_lock:
        existing = _jobs.get(login, {})
        if existing.get("status") == "running":
            return jsonify({"error": f"Fetch already running for {login}"}), 409

    def _run():
        job_id = db.log_fetch_start(login)
        with _jobs_lock:
            _jobs[login] = {
                "status":     "running",
                "message":    "Starting …",
                "started_at": datetime.utcnow().isoformat(),
            }
        try:
            fetcher = gf.GitHubFetcher(token or None)
            data    = fetcher.fetch_all(login)

            with _jobs_lock:
                _jobs[login]["message"] = "Saving to database …"

            db.upsert_profile(data["profile"])
            db.upsert_repos(login, data["repos"])
            db.upsert_commits(login, data["commits"])
            db.upsert_prs(login, data["prs"])
            db.upsert_issues(login, data["issues"])
            db.upsert_languages(login, data["languages"])

            msg = (f"Done — {len(data['repos'])} repos, {len(data['commits'])} commits, "
                   f"{len(data['prs'])} PRs, {len(data['issues'])} issues")
            db.log_fetch_done(job_id, "done", msg)
            with _jobs_lock:
                _jobs[login] = {"status": "done", "message": msg,
                                "started_at": _jobs[login]["started_at"]}

        except Exception as e:
            msg = str(e)
            db.log_fetch_done(job_id, "error", msg)
            with _jobs_lock:
                _jobs[login] = {"status": "error", "message": msg,
                                "started_at": _jobs.get(login, {}).get("started_at", "")}

    t = threading.Thread(target=_run, daemon=True)
    t.start()
    return jsonify({"ok": True, "message": f"Fetch started for {login}"})


@app.route("/api/fetch/status/<login>", methods=["GET"])
def fetch_status(login):
    with _jobs_lock:
        job = _jobs.get(login)
    if job:
        return jsonify(job)
    # Check DB log
    logs = db.get_fetch_log(login)
    if logs:
        return jsonify({"status": logs[0]["status"], "message": logs[0].get("message",""),
                        "started_at": logs[0]["started_at"]})
    return jsonify({"status": "idle", "message": "No fetch started yet"})


# ══════════════════════════════════════════════════════════════════════════════
#  DASHBOARD DATA
# ══════════════════════════════════════════════════════════════════════════════
@app.route("/api/dashboard/<login>", methods=["GET"])
def dashboard(login):
    """Single endpoint returns everything the frontend needs."""
    profile = db.get_profile(login)
    if not profile:
        return jsonify({"error": f"No data for '{login}'. Please fetch first."}), 404

    summary    = db.get_summary(login)
    repos      = db.get_repos(login)
    languages  = db.get_languages(login)
    commits    = db.get_commits(login, limit=300)
    prs        = db.get_prs(login)
    issues     = db.get_issues(login)
    heatmap    = db.get_commit_heatmap(login)
    by_hour    = db.get_commit_by_hour(login)
    by_weekday = db.get_commit_by_weekday(login)

    # ── Commit activity by month ───────────────────────────────────────────────
    monthly_commits: dict = {}
    for c in commits:
        if c["committed_at"]:
            m = c["committed_at"][:7]
            monthly_commits[m] = monthly_commits.get(m, 0) + 1

    # ── PR merge time distribution (hours) ────────────────────────────────────
    pr_merge_times = []
    for p in prs:
        if p["merged_at"] and p["created_at"]:
            try:
                c  = datetime.fromisoformat(p["created_at"].replace("Z",""))
                m  = datetime.fromisoformat(p["merged_at"].replace("Z",""))
                h  = (m - c).total_seconds() / 3600
                pr_merge_times.append(round(h, 1))
            except: pass

    # ── Issue close time distribution (hours) ─────────────────────────────────
    issue_close_times = []
    for i in issues:
        if i["state"] == "closed" and i["closed_at"] and i["created_at"]:
            try:
                c  = datetime.fromisoformat(i["created_at"].replace("Z",""))
                cl = datetime.fromisoformat(i["closed_at"].replace("Z",""))
                h  = (cl - c).total_seconds() / 3600
                issue_close_times.append(round(h, 1))
            except: pass

    # ── Top repos by stars ────────────────────────────────────────────────────
    top_repos = sorted(repos, key=lambda r: r["stargazers"], reverse=True)[:10]

    # ── PR state breakdown ─────────────────────────────────────────────────────
    pr_states = {"open": 0, "closed": 0, "merged": 0}
    for p in prs:
        if p.get("merged_at"):
            pr_states["merged"] += 1
        elif p["state"] == "open":
            pr_states["open"] += 1
        else:
            pr_states["closed"] += 1

    # ── Issue state breakdown ─────────────────────────────────────────────────
    issue_states = {"open": 0, "closed": 0}
    for i in issues:
        issue_states[i["state"]] = issue_states.get(i["state"], 0) + 1

    # ── Code churn per repo ───────────────────────────────────────────────────
    churn: dict = {}
    for c in commits:
        repo = c["repo_full"]
        if repo not in churn:
            churn[repo] = {"additions": 0, "deletions": 0, "commits": 0}
        churn[repo]["additions"] += c.get("additions", 0)
        churn[repo]["deletions"] += c.get("deletions", 0)
        churn[repo]["commits"]   += 1

    return jsonify({
        "profile":          profile,
        "summary":          summary,
        "repos":            repos,
        "top_repos":        top_repos,
        "languages":        languages,
        "heatmap":          heatmap,
        "by_hour":          by_hour,
        "by_weekday":       by_weekday,
        "monthly_commits":  dict(sorted(monthly_commits.items())),
        "pr_states":        pr_states,
        "issue_states":     issue_states,
        "pr_merge_times":   pr_merge_times,
        "issue_close_times":issue_close_times,
        "churn":            churn,
        "recent_commits":   commits[:20],
        "recent_prs":       prs[:20],
        "recent_issues":    issues[:20],
    })


# ── Individual data endpoints (for drill-down) ────────────────────────────────
@app.route("/api/repos/<login>", methods=["GET"])
def repos(login):
    return jsonify(db.get_repos(login))

@app.route("/api/commits/<login>", methods=["GET"])
def commits(login):
    limit = int(request.args.get("limit", 100))
    return jsonify(db.get_commits(login, limit))

@app.route("/api/prs/<login>", methods=["GET"])
def prs(login):
    return jsonify(db.get_prs(login))

@app.route("/api/issues/<login>", methods=["GET"])
def issues(login):
    return jsonify(db.get_issues(login))

@app.route("/api/languages/<login>", methods=["GET"])
def languages(login):
    return jsonify(db.get_languages(login))

@app.route("/api/summary/<login>", methods=["GET"])
def summary(login):
    return jsonify(db.get_summary(login))


# ══════════════════════════════════════════════════════════════════════════════
if __name__ == "__main__":
    print("""
╔══════════════════════════════════════════════╗
║   GitHub Activity Dashboard                 ║
║   http://localhost:8000                     ║
╚══════════════════════════════════════════════╝
  Tip: Set GITHUB_TOKEN env var for higher rate limits.
""")
    app.run(debug=True, port=8000, threaded=True)

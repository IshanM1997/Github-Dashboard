"""
db.py — SQLite persistence layer
All tables are created on first run. No migrations needed.
"""

import sqlite3
import json
import os
from datetime import datetime

DB_PATH = os.path.join(os.path.dirname(__file__), "data", "github_dashboard.db")


def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db():
    """Create all tables if they don't exist."""
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    with get_conn() as conn:
        conn.executescript("""
        -- Tracked profiles (user or org)
        CREATE TABLE IF NOT EXISTS profiles (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            login       TEXT UNIQUE NOT NULL,
            name        TEXT,
            avatar_url  TEXT,
            bio         TEXT,
            type        TEXT DEFAULT 'User',   -- 'User' or 'Organization'
            public_repos INTEGER DEFAULT 0,
            followers   INTEGER DEFAULT 0,
            following   INTEGER DEFAULT 0,
            location    TEXT,
            blog        TEXT,
            created_at  TEXT,
            fetched_at  TEXT NOT NULL
        );

        -- Repositories
        CREATE TABLE IF NOT EXISTS repositories (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            profile_login   TEXT NOT NULL,
            repo_id         INTEGER UNIQUE NOT NULL,
            name            TEXT NOT NULL,
            full_name       TEXT NOT NULL,
            description     TEXT,
            language        TEXT,
            stargazers      INTEGER DEFAULT 0,
            forks           INTEGER DEFAULT 0,
            open_issues     INTEGER DEFAULT 0,
            size            INTEGER DEFAULT 0,
            is_fork         INTEGER DEFAULT 0,
            is_archived     INTEGER DEFAULT 0,
            created_at      TEXT,
            updated_at      TEXT,
            pushed_at       TEXT,
            fetched_at      TEXT NOT NULL,
            FOREIGN KEY (profile_login) REFERENCES profiles(login)
        );

        -- Commits (sampled from top repos)
        CREATE TABLE IF NOT EXISTS commits (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            profile_login TEXT NOT NULL,
            repo_full   TEXT NOT NULL,
            sha         TEXT NOT NULL,
            author      TEXT,
            author_email TEXT,
            message     TEXT,
            committed_at TEXT,
            additions   INTEGER DEFAULT 0,
            deletions   INTEGER DEFAULT 0,
            files_changed INTEGER DEFAULT 0,
            fetched_at  TEXT NOT NULL,
            UNIQUE(sha, repo_full)
        );

        -- Pull Requests
        CREATE TABLE IF NOT EXISTS pull_requests (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            profile_login   TEXT NOT NULL,
            repo_full       TEXT NOT NULL,
            pr_number       INTEGER NOT NULL,
            title           TEXT,
            state           TEXT,
            author          TEXT,
            created_at      TEXT,
            closed_at       TEXT,
            merged_at       TEXT,
            review_comments INTEGER DEFAULT 0,
            commits_count   INTEGER DEFAULT 0,
            additions       INTEGER DEFAULT 0,
            deletions       INTEGER DEFAULT 0,
            fetched_at      TEXT NOT NULL,
            UNIQUE(repo_full, pr_number)
        );

        -- Issues
        CREATE TABLE IF NOT EXISTS issues (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            profile_login TEXT NOT NULL,
            repo_full   TEXT NOT NULL,
            issue_number INTEGER NOT NULL,
            title       TEXT,
            state       TEXT,
            author      TEXT,
            labels      TEXT,   -- JSON array
            created_at  TEXT,
            closed_at   TEXT,
            comments    INTEGER DEFAULT 0,
            fetched_at  TEXT NOT NULL,
            UNIQUE(repo_full, issue_number)
        );

        -- Language bytes per repo
        CREATE TABLE IF NOT EXISTS languages (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            profile_login TEXT NOT NULL,
            repo_full   TEXT NOT NULL,
            language    TEXT NOT NULL,
            bytes       INTEGER DEFAULT 0,
            fetched_at  TEXT NOT NULL,
            UNIQUE(repo_full, language)
        );

        -- Fetch job log
        CREATE TABLE IF NOT EXISTS fetch_log (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            profile_login TEXT NOT NULL,
            status      TEXT NOT NULL,   -- 'running','done','error'
            message     TEXT,
            started_at  TEXT NOT NULL,
            finished_at TEXT
        );
        """)


# ── Profile helpers ────────────────────────────────────────────────────────────
def upsert_profile(data: dict):
    now = datetime.utcnow().isoformat()
    with get_conn() as conn:
        conn.execute("""
            INSERT INTO profiles
              (login,name,avatar_url,bio,type,public_repos,followers,following,location,blog,created_at,fetched_at)
            VALUES (:login,:name,:avatar_url,:bio,:type,:public_repos,:followers,:following,:location,:blog,:created_at,:fetched_at)
            ON CONFLICT(login) DO UPDATE SET
              name=excluded.name, avatar_url=excluded.avatar_url, bio=excluded.bio,
              public_repos=excluded.public_repos, followers=excluded.followers,
              following=excluded.following, location=excluded.location,
              blog=excluded.blog, fetched_at=excluded.fetched_at
        """, {**data, "fetched_at": now})


def get_profiles():
    with get_conn() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT * FROM profiles ORDER BY fetched_at DESC"
        ).fetchall()]


def get_profile(login: str):
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM profiles WHERE login=?", (login,)).fetchone()
        return dict(row) if row else None


def delete_profile(login: str):
    with get_conn() as conn:
        for tbl in ["commits","pull_requests","issues","languages","repositories","fetch_log"]:
            conn.execute(f"DELETE FROM {tbl} WHERE profile_login=?", (login,))
        conn.execute("DELETE FROM profiles WHERE login=?", (login,))


# ── Repository helpers ─────────────────────────────────────────────────────────
def upsert_repos(login: str, repos: list):
    now = datetime.utcnow().isoformat()
    with get_conn() as conn:
        for r in repos:
            conn.execute("""
                INSERT INTO repositories
                  (profile_login,repo_id,name,full_name,description,language,stargazers,forks,
                   open_issues,size,is_fork,is_archived,created_at,updated_at,pushed_at,fetched_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(repo_id) DO UPDATE SET
                  stargazers=excluded.stargazers, forks=excluded.forks,
                  open_issues=excluded.open_issues, updated_at=excluded.updated_at,
                  pushed_at=excluded.pushed_at, fetched_at=excluded.fetched_at
            """, (login, r["repo_id"], r["name"], r["full_name"], r["description"],
                  r["language"], r["stargazers"], r["forks"], r["open_issues"],
                  r["size"], r["is_fork"], r["is_archived"],
                  r["created_at"], r["updated_at"], r["pushed_at"], now))


def get_repos(login: str):
    with get_conn() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT * FROM repositories WHERE profile_login=? ORDER BY stargazers DESC",
            (login,)
        ).fetchall()]


# ── Commit helpers ─────────────────────────────────────────────────────────────
def upsert_commits(login: str, commits: list):
    now = datetime.utcnow().isoformat()
    with get_conn() as conn:
        for c in commits:
            conn.execute("""
                INSERT OR IGNORE INTO commits
                  (profile_login,repo_full,sha,author,author_email,message,
                   committed_at,additions,deletions,files_changed,fetched_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?)
            """, (login, c["repo_full"], c["sha"], c["author"], c["author_email"],
                  c["message"], c["committed_at"], c["additions"],
                  c["deletions"], c["files_changed"], now))


def get_commits(login: str, limit: int = 500):
    with get_conn() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT * FROM commits WHERE profile_login=? ORDER BY committed_at DESC LIMIT ?",
            (login, limit)
        ).fetchall()]


def get_commit_heatmap(login: str):
    """Daily commit counts for heatmap."""
    with get_conn() as conn:
        rows = conn.execute("""
            SELECT DATE(committed_at) as day, COUNT(*) as count
            FROM commits WHERE profile_login=?
            GROUP BY day ORDER BY day
        """, (login,)).fetchall()
        return [dict(r) for r in rows]


def get_commit_by_hour(login: str):
    with get_conn() as conn:
        rows = conn.execute("""
            SELECT CAST(strftime('%H', committed_at) AS INTEGER) as hour,
                   COUNT(*) as count
            FROM commits WHERE profile_login=?
            GROUP BY hour ORDER BY hour
        """, (login,)).fetchall()
        return [dict(r) for r in rows]


def get_commit_by_weekday(login: str):
    with get_conn() as conn:
        rows = conn.execute("""
            SELECT CAST(strftime('%w', committed_at) AS INTEGER) as weekday,
                   COUNT(*) as count
            FROM commits WHERE profile_login=?
            GROUP BY weekday ORDER BY weekday
        """, (login,)).fetchall()
        return [dict(r) for r in rows]


# ── PR helpers ─────────────────────────────────────────────────────────────────
def upsert_prs(login: str, prs: list):
    now = datetime.utcnow().isoformat()
    with get_conn() as conn:
        for p in prs:
            conn.execute("""
                INSERT INTO pull_requests
                  (profile_login,repo_full,pr_number,title,state,author,
                   created_at,closed_at,merged_at,review_comments,
                   commits_count,additions,deletions,fetched_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(repo_full,pr_number) DO UPDATE SET
                  state=excluded.state, closed_at=excluded.closed_at,
                  merged_at=excluded.merged_at, fetched_at=excluded.fetched_at
            """, (login, p["repo_full"], p["pr_number"], p["title"], p["state"],
                  p["author"], p["created_at"], p["closed_at"], p["merged_at"],
                  p["review_comments"], p["commits_count"],
                  p["additions"], p["deletions"], now))


def get_prs(login: str):
    with get_conn() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT * FROM pull_requests WHERE profile_login=? ORDER BY created_at DESC",
            (login,)
        ).fetchall()]


# ── Issue helpers ──────────────────────────────────────────────────────────────
def upsert_issues(login: str, issues: list):
    now = datetime.utcnow().isoformat()
    with get_conn() as conn:
        for i in issues:
            conn.execute("""
                INSERT INTO issues
                  (profile_login,repo_full,issue_number,title,state,author,
                   labels,created_at,closed_at,comments,fetched_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(repo_full,issue_number) DO UPDATE SET
                  state=excluded.state, closed_at=excluded.closed_at,
                  fetched_at=excluded.fetched_at
            """, (login, i["repo_full"], i["issue_number"], i["title"],
                  i["state"], i["author"], json.dumps(i.get("labels",[])),
                  i["created_at"], i["closed_at"], i["comments"], now))


def get_issues(login: str):
    with get_conn() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT * FROM issues WHERE profile_login=? ORDER BY created_at DESC",
            (login,)
        ).fetchall()]


# ── Language helpers ───────────────────────────────────────────────────────────
def upsert_languages(login: str, lang_rows: list):
    now = datetime.utcnow().isoformat()
    with get_conn() as conn:
        for l in lang_rows:
            conn.execute("""
                INSERT INTO languages (profile_login,repo_full,language,bytes,fetched_at)
                VALUES (?,?,?,?,?)
                ON CONFLICT(repo_full,language) DO UPDATE SET
                  bytes=excluded.bytes, fetched_at=excluded.fetched_at
            """, (login, l["repo_full"], l["language"], l["bytes"], now))


def get_languages(login: str):
    with get_conn() as conn:
        rows = conn.execute("""
            SELECT language, SUM(bytes) as total_bytes
            FROM languages WHERE profile_login=?
            GROUP BY language ORDER BY total_bytes DESC
        """, (login,)).fetchall()
        return [dict(r) for r in rows]


# ── Fetch log ──────────────────────────────────────────────────────────────────
def log_fetch_start(login: str) -> int:
    now = datetime.utcnow().isoformat()
    with get_conn() as conn:
        cur = conn.execute(
            "INSERT INTO fetch_log (profile_login,status,started_at) VALUES (?,?,?)",
            (login, "running", now)
        )
        return cur.lastrowid


def log_fetch_done(job_id: int, status: str, message: str = ""):
    now = datetime.utcnow().isoformat()
    with get_conn() as conn:
        conn.execute(
            "UPDATE fetch_log SET status=?,message=?,finished_at=? WHERE id=?",
            (status, message, now, job_id)
        )


def get_fetch_log(login: str):
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM fetch_log WHERE profile_login=? ORDER BY started_at DESC LIMIT 10",
            (login,)
        ).fetchall()
        return [dict(r) for r in rows]


# ── Summary stats ──────────────────────────────────────────────────────────────
def get_summary(login: str) -> dict:
    with get_conn() as conn:
        commits_total  = conn.execute("SELECT COUNT(*) FROM commits  WHERE profile_login=?", (login,)).fetchone()[0]
        prs_total      = conn.execute("SELECT COUNT(*) FROM pull_requests WHERE profile_login=?", (login,)).fetchone()[0]
        prs_merged     = conn.execute("SELECT COUNT(*) FROM pull_requests WHERE profile_login=? AND merged_at IS NOT NULL", (login,)).fetchone()[0]
        issues_total   = conn.execute("SELECT COUNT(*) FROM issues WHERE profile_login=?", (login,)).fetchone()[0]
        issues_closed  = conn.execute("SELECT COUNT(*) FROM issues WHERE profile_login=? AND state='closed'", (login,)).fetchone()[0]
        repos_total    = conn.execute("SELECT COUNT(*) FROM repositories WHERE profile_login=?", (login,)).fetchone()[0]
        top_lang       = conn.execute("""
            SELECT language FROM languages WHERE profile_login=? AND language IS NOT NULL
            GROUP BY language ORDER BY SUM(bytes) DESC LIMIT 1
        """, (login,)).fetchone()
        stars_total    = conn.execute("SELECT SUM(stargazers) FROM repositories WHERE profile_login=?", (login,)).fetchone()[0] or 0

        # Avg PR merge time in hours
        pr_times = conn.execute("""
            SELECT created_at, merged_at FROM pull_requests
            WHERE profile_login=? AND merged_at IS NOT NULL AND created_at IS NOT NULL
        """, (login,)).fetchall()
        avg_merge_h = None
        if pr_times:
            diffs = []
            for row in pr_times:
                try:
                    c = datetime.fromisoformat(row[0].replace("Z",""))
                    m = datetime.fromisoformat(row[1].replace("Z",""))
                    diffs.append((m - c).total_seconds() / 3600)
                except: pass
            if diffs:
                avg_merge_h = round(sum(diffs) / len(diffs), 1)

        # Avg issue close time in hours
        issue_times = conn.execute("""
            SELECT created_at, closed_at FROM issues
            WHERE profile_login=? AND state='closed' AND closed_at IS NOT NULL
        """, (login,)).fetchall()
        avg_close_h = None
        if issue_times:
            diffs = []
            for row in issue_times:
                try:
                    c = datetime.fromisoformat(row[0].replace("Z",""))
                    cl = datetime.fromisoformat(row[1].replace("Z",""))
                    diffs.append((cl - c).total_seconds() / 3600)
                except: pass
            if diffs:
                avg_close_h = round(sum(diffs) / len(diffs), 1)

        return {
            "commits_total":  commits_total,
            "prs_total":      prs_total,
            "prs_merged":     prs_merged,
            "pr_merge_rate":  round(prs_merged / prs_total * 100, 1) if prs_total else 0,
            "avg_pr_merge_h": avg_merge_h,
            "issues_total":   issues_total,
            "issues_closed":  issues_closed,
            "issue_close_rate": round(issues_closed / issues_total * 100, 1) if issues_total else 0,
            "avg_issue_close_h": avg_close_h,
            "repos_total":    repos_total,
            "stars_total":    stars_total,
            "top_language":   top_lang[0] if top_lang else None,
        }

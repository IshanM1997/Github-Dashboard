"""
github_fetcher.py — GitHub REST API v3 client
Fetches: profile, repos, commits, PRs, issues, languages
Handles rate limiting, pagination, and token auth.
"""

import time
import requests
from datetime import datetime, timezone
from typing import Optional


class GitHubFetcher:
    BASE = "https://api.github.com"

    def __init__(self, token: Optional[str] = None):
        self.session = requests.Session()
        self.session.headers.update({
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "GitHub-Dashboard/1.0",
        })
        if token:
            self.session.headers["Authorization"] = f"Bearer {token}"

    def _get(self, path: str, params: dict = None, retries: int = 3) -> dict | list | None:
        url = f"{self.BASE}/{path.lstrip('/')}"
        for attempt in range(retries):
            try:
                r = self.session.get(url, params=params, timeout=15)
                # Rate limit handling
                if r.status_code == 403 and "rate limit" in r.text.lower():
                    reset = int(r.headers.get("X-RateLimit-Reset", time.time() + 60))
                    wait  = max(reset - time.time(), 1)
                    print(f"  Rate limited. Waiting {wait:.0f}s …")
                    time.sleep(min(wait, 60))
                    continue
                if r.status_code == 404:
                    return None
                if r.status_code == 409:  # empty repo
                    return []
                r.raise_for_status()
                return r.json()
            except requests.RequestException as e:
                if attempt == retries - 1:
                    raise
                time.sleep(2 ** attempt)
        return None

    def _paginate(self, path: str, params: dict = None, max_pages: int = 5) -> list:
        """Fetch up to max_pages of results."""
        params = params or {}
        params.setdefault("per_page", 100)
        results = []
        for page in range(1, max_pages + 1):
            params["page"] = page
            data = self._get(path, params)
            if not data:
                break
            results.extend(data)
            if len(data) < params["per_page"]:
                break
        return results

    # ── Profile ────────────────────────────────────────────────────────────────
    def fetch_profile(self, login: str) -> dict:
        data = self._get(f"users/{login}")
        if not data:
            raise ValueError(f"User/org '{login}' not found on GitHub")
        return {
            "login":        data["login"],
            "name":         data.get("name") or data["login"],
            "avatar_url":   data.get("avatar_url"),
            "bio":          data.get("bio"),
            "type":         data.get("type", "User"),
            "public_repos": data.get("public_repos", 0),
            "followers":    data.get("followers", 0),
            "following":    data.get("following", 0),
            "location":     data.get("location"),
            "blog":         data.get("blog"),
            "created_at":   data.get("created_at"),
        }

    # ── Repositories ───────────────────────────────────────────────────────────
    def fetch_repos(self, login: str, profile_type: str = "User") -> list:
        if profile_type == "Organization":
            path = f"orgs/{login}/repos"
        else:
            path = f"users/{login}/repos"

        raw = self._paginate(path, {"type": "all", "sort": "pushed"}, max_pages=3)
        repos = []
        for r in raw:
            repos.append({
                "repo_id":     r["id"],
                "name":        r["name"],
                "full_name":   r["full_name"],
                "description": r.get("description"),
                "language":    r.get("language"),
                "stargazers":  r.get("stargazers_count", 0),
                "forks":       r.get("forks_count", 0),
                "open_issues": r.get("open_issues_count", 0),
                "size":        r.get("size", 0),
                "is_fork":     1 if r.get("fork") else 0,
                "is_archived": 1 if r.get("archived") else 0,
                "created_at":  r.get("created_at"),
                "updated_at":  r.get("updated_at"),
                "pushed_at":   r.get("pushed_at"),
            })
        return repos

    # ── Commits ────────────────────────────────────────────────────────────────
    def fetch_commits(self, login: str, repos: list, max_repos: int = 8, per_repo: int = 50) -> list:
        """Sample commits from the most recently pushed non-fork repos."""
        active = [r for r in repos if not r["is_fork"] and not r["is_archived"]]
        active.sort(key=lambda r: r.get("pushed_at") or "", reverse=True)
        target_repos = active[:max_repos]

        all_commits = []
        for repo in target_repos:
            print(f"  Fetching commits: {repo['full_name']}")
            try:
                raw = self._paginate(
                    f"repos/{repo['full_name']}/commits",
                    {"author": login, "per_page": per_repo},
                    max_pages=1,
                )
                for c in raw:
                    commit  = c.get("commit", {})
                    author  = commit.get("author") or {}
                    stats   = c.get("stats") or {}
                    all_commits.append({
                        "repo_full":      repo["full_name"],
                        "sha":            c["sha"],
                        "author":         (c.get("author") or {}).get("login") or author.get("name"),
                        "author_email":   author.get("email"),
                        "message":        (commit.get("message") or "")[:200],
                        "committed_at":   author.get("date"),
                        "additions":      stats.get("additions", 0),
                        "deletions":      stats.get("deletions", 0),
                        "files_changed":  len(c.get("files") or []),
                    })
            except Exception as e:
                print(f"  Skipping commits for {repo['full_name']}: {e}")
        return all_commits

    # ── Pull Requests ──────────────────────────────────────────────────────────
    def fetch_prs(self, login: str, repos: list, max_repos: int = 8, per_repo: int = 30) -> list:
        active = [r for r in repos if not r["is_fork"]]
        active.sort(key=lambda r: r.get("pushed_at") or "", reverse=True)

        all_prs = []
        for repo in active[:max_repos]:
            print(f"  Fetching PRs: {repo['full_name']}")
            try:
                raw = self._paginate(
                    f"repos/{repo['full_name']}/pulls",
                    {"state": "all", "per_page": per_repo, "sort": "updated", "direction": "desc"},
                    max_pages=1,
                )
                for pr in raw:
                    all_prs.append({
                        "repo_full":      repo["full_name"],
                        "pr_number":      pr["number"],
                        "title":          pr.get("title", "")[:200],
                        "state":          pr["state"],
                        "author":         (pr.get("user") or {}).get("login"),
                        "created_at":     pr.get("created_at"),
                        "closed_at":      pr.get("closed_at"),
                        "merged_at":      pr.get("merged_at"),
                        "review_comments":pr.get("review_comments", 0),
                        "commits_count":  pr.get("commits", 0),
                        "additions":      pr.get("additions", 0),
                        "deletions":      pr.get("deletions", 0),
                    })
            except Exception as e:
                print(f"  Skipping PRs for {repo['full_name']}: {e}")
        return all_prs

    # ── Issues ─────────────────────────────────────────────────────────────────
    def fetch_issues(self, login: str, repos: list, max_repos: int = 8, per_repo: int = 30) -> list:
        active = [r for r in repos if not r["is_fork"]]
        active.sort(key=lambda r: r.get("pushed_at") or "", reverse=True)

        all_issues = []
        for repo in active[:max_repos]:
            print(f"  Fetching issues: {repo['full_name']}")
            try:
                raw = self._paginate(
                    f"repos/{repo['full_name']}/issues",
                    {"state": "all", "per_page": per_repo, "sort": "updated", "direction": "desc"},
                    max_pages=1,
                )
                for iss in raw:
                    if "pull_request" in iss:
                        continue   # skip PRs that appear in issues list
                    all_issues.append({
                        "repo_full":    repo["full_name"],
                        "issue_number": iss["number"],
                        "title":        iss.get("title", "")[:200],
                        "state":        iss["state"],
                        "author":       (iss.get("user") or {}).get("login"),
                        "labels":       [l["name"] for l in iss.get("labels", [])],
                        "created_at":   iss.get("created_at"),
                        "closed_at":    iss.get("closed_at"),
                        "comments":     iss.get("comments", 0),
                    })
            except Exception as e:
                print(f"  Skipping issues for {repo['full_name']}: {e}")
        return all_issues

    # ── Languages ──────────────────────────────────────────────────────────────
    def fetch_languages(self, login: str, repos: list, max_repos: int = 15) -> list:
        active = [r for r in repos if not r["is_fork"]]
        active.sort(key=lambda r: r.get("stargazers", 0), reverse=True)

        lang_rows = []
        for repo in active[:max_repos]:
            print(f"  Fetching languages: {repo['full_name']}")
            try:
                raw = self._get(f"repos/{repo['full_name']}/languages") or {}
                for lang, bytes_count in raw.items():
                    lang_rows.append({
                        "repo_full": repo["full_name"],
                        "language":  lang,
                        "bytes":     bytes_count,
                    })
                time.sleep(0.1)   # gentle throttle
            except Exception as e:
                print(f"  Skipping languages for {repo['full_name']}: {e}")
        return lang_rows

    # ── Full fetch ─────────────────────────────────────────────────────────────
    def fetch_all(self, login: str, token: str = None) -> dict:
        """Orchestrate a complete data pull for a user/org."""
        print(f"\n[GitHub] Fetching profile: {login}")
        profile = self.fetch_profile(login)

        print(f"[GitHub] Fetching repositories …")
        repos = self.fetch_repos(login, profile["type"])
        print(f"  → {len(repos)} repos found")

        print(f"[GitHub] Fetching commits …")
        commits = self.fetch_commits(login, repos)
        print(f"  → {len(commits)} commits sampled")

        print(f"[GitHub] Fetching pull requests …")
        prs = self.fetch_prs(login, repos)
        print(f"  → {len(prs)} PRs fetched")

        print(f"[GitHub] Fetching issues …")
        issues = self.fetch_issues(login, repos)
        print(f"  → {len(issues)} issues fetched")

        print(f"[GitHub] Fetching language stats …")
        languages = self.fetch_languages(login, repos)
        print(f"  → {len(languages)} language rows fetched")

        return {
            "profile":   profile,
            "repos":     repos,
            "commits":   commits,
            "prs":       prs,
            "issues":    issues,
            "languages": languages,
        }

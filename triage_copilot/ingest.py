"""Normalize synthetic fixture or read repository issues from GitHub."""

import json
import os
import re
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, build_opener

from .providers import _NoRedirect


def normalize(repo, raw):
    number = int(raw["number"])
    return {
        "id": f"{repo}#{number}",
        "repo": repo,
        "number": number,
        "title": str(raw["title"]),
        "body": str(raw.get("body") or ""),
        "state": str(raw.get("state") or "open"),
        "state_reason": raw.get("state_reason"),
        "comments_count": int(raw.get("comments_count", raw.get("comments", 0))),
        "url": str(raw.get("html_url") or raw.get("url") or ""),
        "updated_at": str(raw.get("updated_at") or ""),
    }


def load_fixture(path):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return [normalize(data["repo"], item) for item in data["issues"]]


def fetch_github_issues(repo, limit=50):
    if not re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9_.-]+", repo) or repo.split("/")[1] in (".", ".."):
        raise ValueError("GitHub repository must use OWNER/REPO")
    if limit < 1:
        raise ValueError("Issue limit must be positive")
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "issue-triage-copilot"}
    if token := os.environ.get("GITHUB_TOKEN"):
        headers["Authorization"] = "Bearer " + token
    issues = []
    page = 1
    opener = build_opener(_NoRedirect())
    while len(issues) < limit:
        query = urlencode({"per_page": 100, "page": page, "state": "all",
                           "sort": "updated", "direction": "desc"})
        request = Request(f"https://api.github.com/repos/{repo}/issues?{query}", headers=headers)
        try:
            with opener.open(request, timeout=30) as response:
                batch = json.load(response)
        except HTTPError as exc:
            exc.close()
            raise
        issues.extend(normalize(repo, item) for item in batch if "pull_request" not in item)
        if len(batch) < 100:
            break
        page += 1
    return issues[:limit]

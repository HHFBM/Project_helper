from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
from pathlib import Path
from urllib.parse import urlparse


GITHUB_HTTP_RE = re.compile(r"^https?://github\.com/([^/\s]+)/([^/\s]+?)(?:\.git)?/?$")
GITHUB_SSH_RE = re.compile(r"^git@github\.com:([^/\s]+)/([^/\s]+?)(?:\.git)?$")


def normalize_github_url(repo_url: str) -> tuple[str, str, str]:
    value = repo_url.strip()
    match = GITHUB_HTTP_RE.match(value) or GITHUB_SSH_RE.match(value)
    if not match:
        parsed = urlparse(value)
        if parsed.netloc != "github.com":
            raise ValueError("只支持 github.com 仓库地址")
        parts = [part for part in parsed.path.split("/") if part]
        if len(parts) < 2:
            raise ValueError("GitHub 仓库地址需要包含 owner/repo")
        owner, repo = parts[0], parts[1].removesuffix(".git")
    else:
        owner, repo = match.group(1), match.group(2).removesuffix(".git")
    return owner, repo, f"https://github.com/{owner}/{repo}.git"


def repo_cache_path(repos_dir: Path, clone_url: str) -> Path:
    digest = hashlib.sha1(clone_url.encode("utf-8")).hexdigest()[:12]
    owner, repo, _ = normalize_github_url(clone_url)
    return repos_dir / f"{owner}__{repo}__{digest}"


def clone_or_update_repo(clone_url: str, repos_dir: Path) -> Path:
    target = repo_cache_path(repos_dir, clone_url)
    if (target / ".git").exists():
        subprocess.run(["git", "-C", str(target), "fetch", "--depth", "1", "origin"], check=False, timeout=60)
        subprocess.run(["git", "-C", str(target), "pull", "--ff-only"], check=False, timeout=60)
        return target

    if target.exists():
        shutil.rmtree(target)
    subprocess.run(["git", "clone", "--depth", "1", clone_url, str(target)], check=True, timeout=180)
    return target

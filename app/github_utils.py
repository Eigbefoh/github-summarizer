from __future__ import annotations

import base64
import json
import os
from dataclasses import dataclass
from typing import Any, Dict, Optional
from urllib.parse import urlparse

import requests

MAX_FILES_DISCOVERED = 500
MAX_FILES_FETCHED = 15
MAX_CHARS_PER_FILE = 2000
MAX_TOTAL_CONTEXT_CHARS = 12000

GITHUB_API_BASE = "https://api.github.com"
RAW_ACCEPT_HEADER = "application/vnd.github.v3.raw"

IGNORED_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build"}
IGNORED_EXTENSIONS = {
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".svg",
    ".ico",
    ".pdf",
    ".zip",
    ".exe",
    ".pyc",
    ".lock",
}
IGNORED_FILENAMES = {"package-lock.json", "yarn.lock", "poetry.lock", "Pipfile.lock"}

HIGH_PRIORITY_FILENAMES = {
    "readme.md",
    "readme.txt",
    "requirements.txt",
    "pyproject.toml",
    "setup.py",
    "setup.cfg",
    "package.json",
    "tsconfig.json",
    "dockerfile",
    "compose.yaml",
    "docker-compose.yml",
    "makefile",
    ".env.example",
}
ENTRYPOINT_FILENAMES = {"main.py", "app.py", "server.py", "index.js", "index.ts", "main.ts", "main.js"}


@dataclass
class RepoContext:
    owner: str
    repo: str
    default_branch: str
    repo_description: Optional[str]
    primary_language: Optional[str]
    readme_text: str
    file_tree: list[str]
    context_text: str


class GitHubRepoError(Exception):
    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.message = message


def parse_github_url(github_url: str) -> tuple[str, str]:
    parsed = urlparse(github_url)
    host = (parsed.netloc or "").lower()
    if host not in {"github.com", "www.github.com"}:
        raise GitHubRepoError(400, "github_url must be a GitHub URL like https://github.com/owner/repo")

    parts = [p for p in parsed.path.split("/") if p]
    if len(parts) < 2:
        raise GitHubRepoError(400, "Invalid GitHub URL format. Expected: https://github.com/owner/repo")

    return parts[0], parts[1]


def github_get(url: str, *, accept: Optional[str] = None, timeout: int = 15) -> requests.Response:
    headers: Dict[str, str] = {"User-Agent": "nebius-assignment-fastapi"}
    if accept:
        headers["Accept"] = accept

    token = os.getenv("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"

    try:
        resp = requests.get(url, headers=headers, timeout=timeout)
    except requests.RequestException:
        raise GitHubRepoError(502, "Failed to reach GitHub. Please try again.")

    if resp.status_code == 404:
        raise GitHubRepoError(404, "GitHub resource not found.")

    if resp.status_code == 403:
        reset = resp.headers.get("X-RateLimit-Reset")
        remaining = resp.headers.get("X-RateLimit-Remaining")
        if remaining == "0" and reset:
            raise GitHubRepoError(
                403,
                f"GitHub rate limit exceeded. Set GITHUB_TOKEN or retry after reset (epoch={reset}).",
            )
        raise GitHubRepoError(403, "GitHub forbidden. Repo may be private or token lacks access.")

    if resp.status_code >= 400:
        raise GitHubRepoError(502, "GitHub API error. Please try again later.")

    return resp


def fetch_repo_metadata(owner: str, repo: str) -> Dict[str, Any]:
    return github_get(f"{GITHUB_API_BASE}/repos/{owner}/{repo}").json()


def fetch_readme_raw(owner: str, repo: str, ref: Optional[str] = None) -> str:
    url = f"{GITHUB_API_BASE}/repos/{owner}/{repo}/readme"
    if ref:
        url = f"{url}?ref={ref}"

    try:
        resp = github_get(url, accept=RAW_ACCEPT_HEADER)
    except GitHubRepoError as e:
        if e.status_code == 404:
            return "No README available."
        raise

    return (resp.text or "")[:MAX_CHARS_PER_FILE]


def fetch_branch_head_sha(owner: str, repo: str, branch: str) -> str:
    data = github_get(f"{GITHUB_API_BASE}/repos/{owner}/{repo}/branches/{branch}").json()
    try:
        return data["commit"]["sha"]
    except KeyError:
        raise GitHubRepoError(502, "Unexpected GitHub response when reading branch head SHA.")


def fetch_tree_sha(owner: str, repo: str, commit_sha: str) -> str:
    data = github_get(f"{GITHUB_API_BASE}/repos/{owner}/{repo}/git/commits/{commit_sha}").json()
    try:
        return data["tree"]["sha"]
    except KeyError:
        raise GitHubRepoError(502, "Unexpected GitHub response when reading tree SHA.")


def fetch_tree_paths(owner: str, repo: str, tree_sha: str) -> tuple[list[str], bool]:
    data = github_get(f"{GITHUB_API_BASE}/repos/{owner}/{repo}/git/trees/{tree_sha}?recursive=1").json()
    truncated = bool(data.get("truncated", False))
    items = data.get("tree", [])

    paths: list[str] = []
    for item in items:
        if item.get("type") == "blob":
            p = item.get("path")
            if p:
                paths.append(p)

    return paths, truncated


def filter_and_cap_paths(paths: list[str]) -> list[str]:
    filtered: list[str] = []
    for p in paths:
        parts = p.split("/")
        if any(seg in IGNORED_DIRS for seg in parts):
            continue

        filename = parts[-1]
        if filename in IGNORED_FILENAMES:
            continue

        lower = filename.lower()
        if any(lower.endswith(ext) for ext in IGNORED_EXTENSIONS):
            continue

        filtered.append(p)
        if len(filtered) >= MAX_FILES_DISCOVERED:
            break

    return filtered


def score_path(path: str) -> int:
    p = path.lower()
    filename = p.split("/")[-1]

    score = 0
    if filename in HIGH_PRIORITY_FILENAMES:
        score += 100
    if filename in ENTRYPOINT_FILENAMES:
        score += 80
    if p.startswith(("app/", "src/", "lib/")):
        score += 20
    if p.startswith(".github/workflows/"):
        score += 15
    if p.startswith("tests/") or "/tests/" in p:
        score -= 10
    score -= p.count("/")
    return score


def select_candidate_files(paths: list[str]) -> list[str]:
    ranked = sorted(paths, key=lambda p: (-score_path(p), len(p), p.lower()))
    return ranked[:MAX_FILES_FETCHED]


def safe_truncate(text: str, limit: int) -> str:
    return (text or "")[:limit]


def fetch_file_content_raw(owner: str, repo: str, path: str, ref: str) -> str:
    url = f"{GITHUB_API_BASE}/repos/{owner}/{repo}/contents/{path}?ref={ref}"
    data = github_get(url).json()

    if isinstance(data, list):
        return ""

    content_b64 = data.get("content")
    encoding = data.get("encoding")
    if not content_b64 or encoding != "base64":
        return ""

    try:
        raw_bytes = base64.b64decode(content_b64, validate=False)
    except Exception:
        return ""

    return raw_bytes.decode("utf-8", errors="ignore")


def build_snippets(owner: str, repo: str, ref: str, selected_paths: list[str]) -> list[tuple[str, str]]:
    snippets: list[tuple[str, str]] = []
    for path in selected_paths:
        try:
            text = fetch_file_content_raw(owner, repo, path, ref)
        except GitHubRepoError as e:
            if e.status_code == 404:
                continue
            raise

        snippet = safe_truncate(text, MAX_CHARS_PER_FILE).strip()
        if snippet:
            snippets.append((path, snippet))

    return snippets


def summarize_tree_for_context(paths: list[str], limit: int = 120) -> str:
    head = paths[:limit]
    lines = "\n".join(f"- {p}" for p in head)
    if len(paths) <= limit:
        return lines
    return lines + f"\n- ... ({len(paths) - limit} more)"


def derive_repo_signals(file_tree: list[str], selected_paths: list[str]) -> Dict[str, Any]:
    paths_lower = [p.lower() for p in file_tree]
    top_dirs = sorted({p.split("/", 1)[0] for p in file_tree if "/" in p})

    def has_any(names: list[str]) -> bool:
        names_l = [n.lower() for n in names]
        return any(p.endswith(n) for p in paths_lower for n in names_l)

    def has_dir(prefixes: list[str]) -> bool:
        prefixes_l = [pr.lower().rstrip("/") + "/" for pr in prefixes]
        return any(p.startswith(pr) for p in paths_lower for pr in prefixes_l)

    exts = {
        "python": (".py",),
        "javascript": (".js", ".jsx"),
        "typescript": (".ts", ".tsx"),
        "go": (".go",),
        "rust": (".rs",),
        "java": (".java",),
        "kotlin": (".kt",),
        "c_cpp": (".c", ".cc", ".cpp", ".h", ".hpp"),
        "csharp": (".cs",),
        "swift": (".swift",),
    }

    language_signals: Dict[str, bool] = {}
    for lang, endings in exts.items():
        if any(p.endswith(endings) for p in paths_lower):
            language_signals[lang] = True

    return {
        "dirs_present": top_dirs[:25],
        "has_src_dir": has_dir(["src"]),
        "has_app_dir": has_dir(["app"]),
        "has_tests_dir": has_dir(["tests"]) or any("/tests/" in p for p in paths_lower),
        "has_docs_dir": has_dir(["docs"]) or any(p.startswith("doc/") for p in paths_lower),
        "has_github_actions": has_dir([".github/workflows"]),
        "has_dockerfile": has_any(["Dockerfile"]),
        "has_compose": has_any(["docker-compose.yml", "docker-compose.yaml"]),
        "has_pyproject": has_any(["pyproject.toml"]),
        "has_setup_py": has_any(["setup.py"]),
        "has_requirements": has_any(["requirements.txt", "requirements-dev.txt"]),
        "has_pipfile": has_any(["pipfile"]),
        "has_poetry_lock": has_any(["poetry.lock"]),
        "has_package_json": has_any(["package.json"]),
        "has_pnpm_lock": has_any(["pnpm-lock.yaml"]),
        "has_yarn_lock": has_any(["yarn.lock"]),
        "has_go_mod": has_any(["go.mod"]),
        "has_cargo_toml": has_any(["cargo.toml"]),
        "has_makefile": has_any(["Makefile"]),
        "has_gradle": has_any(["build.gradle", "build.gradle.kts", "settings.gradle", "settings.gradle.kts"]),
        "has_maven": has_any(["pom.xml"]),
        "has_bazel": has_any(["WORKSPACE", "WORKSPACE.bazel", "BUILD", "BUILD.bazel"]),
        "language_signals": language_signals,
        "selected_files": selected_paths,
    }


def format_context(
    meta: Dict[str, Any],
    owner: str,
    repo: str,
    default_branch: str,
    readme_text: str,
    file_tree: list[str],
    snippets: list[tuple[str, str]],
    selected_paths: list[str],
) -> str:
    description = meta.get("description") or "No description"
    language = meta.get("language") or "Unknown"
    stars = meta.get("stargazers_count", 0)
    forks = meta.get("forks_count", 0)

    parts: list[str] = []
    parts.append(
        f"Repo: {owner}/{repo}\n"
        f"Description: {description}\n"
        f"Primary language: {language}\n"
        f"Default branch: {default_branch}\n"
        f"Stars: {stars} | Forks: {forks}\n"
    )

    parts.append(f"README (first {MAX_CHARS_PER_FILE} chars):\n{safe_truncate(readme_text, MAX_CHARS_PER_FILE)}\n")

    signals = derive_repo_signals(file_tree=file_tree, selected_paths=selected_paths)
    parts.append("Repo signals (ground truth):\n" + json.dumps(signals, ensure_ascii=False) + "\n")

    parts.append("File tree (filtered, sample):\n" + summarize_tree_for_context(file_tree) + "\n")

    if snippets:
        selected_list = ", ".join(p for p, _ in snippets)
        parts.append(f"Selected files ({len(snippets)} max {MAX_FILES_FETCHED}): {selected_list}\n")
        for path, snippet in snippets:
            parts.append(f"### {path}\n{snippet}\n")

    context = "\n".join(parts)
    return context[:MAX_TOTAL_CONTEXT_CHARS]


def build_repo_context(github_url: str) -> RepoContext:
    owner, repo = parse_github_url(github_url)

    meta = fetch_repo_metadata(owner, repo)
    default_branch = meta.get("default_branch") or "main"

    readme_text = fetch_readme_raw(owner, repo, ref=default_branch)

    commit_sha = fetch_branch_head_sha(owner, repo, default_branch)
    tree_sha = fetch_tree_sha(owner, repo, commit_sha)
    raw_paths, _truncated = fetch_tree_paths(owner, repo, tree_sha)
    file_tree = filter_and_cap_paths(raw_paths)

    selected_paths = select_candidate_files(file_tree)
    snippets = build_snippets(owner, repo, default_branch, selected_paths)

    context_text = format_context(
        meta=meta,
        owner=owner,
        repo=repo,
        default_branch=default_branch,
        readme_text=readme_text,
        file_tree=file_tree,
        snippets=snippets,
        selected_paths=selected_paths,
    )

    return RepoContext(
        owner=owner,
        repo=repo,
        default_branch=default_branch,
        repo_description=meta.get("description"),
        primary_language=meta.get("language"),
        readme_text=readme_text,
        file_tree=file_tree,
        context_text=context_text,
    )
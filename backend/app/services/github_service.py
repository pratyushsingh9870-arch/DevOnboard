from concurrent.futures import ThreadPoolExecutor
import json
import logging
import re
from typing import Dict, List, Optional, Tuple
from urllib.parse import urlparse

from github import Auth, Github, GithubException, RateLimitExceededException

from ..config import get_settings

logger = logging.getLogger(__name__)

_OWNER_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?$")
_REPO_RE = re.compile(r"^[A-Za-z0-9._-]{1,100}$")

_IGNORED_DIRS = (
    ".git/",
    "node_modules/",
    "venv/",
    ".venv/",
    "env/",
    "__pycache__/",
    "dist/",
    "build/",
    ".next/",
    ".nuxt/",
    "coverage/",
    "target/",
)

_SECONDARY_MANIFEST_PREFIXES = (
    "examples/",
    "example/",
    "samples/",
    "sample/",
    "docs/",
    "doc/",
    "tests/",
    "test/",
    "benchmarks/",
    "fixtures/",
)

_SENSITIVE_BASENAMES = {
    ".env",
    ".env.local",
    ".env.production",
    ".env.development",
    ".env.staging",
    ".env.test",
    ".npmrc",
    ".pypirc",
    "id_rsa",
    "id_ed25519",
    "credentials.json",
    "service-account.json",
}

_SENSITIVE_SUFFIXES = (
    ".pem",
    ".key",
    ".p12",
    ".pfx",
    ".jks",
    ".keystore",
    ".tfstate",
    ".tfstate.backup",
)

_SECRET_PATTERNS = [
    re.compile(r"sk-or-v1-[A-Za-z0-9]{16,}"),
    re.compile(r"sk-[A-Za-z0-9_-]{20,}"),
    re.compile(r"ghp_[A-Za-z0-9]{20,}"),
    re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"),
]

_DOCKER_FILENAMES = {
    "dockerfile",
    "docker-compose.yml",
    "docker-compose.yaml",
    "compose.yml",
    "compose.yaml",
}


class InvalidRepoURLError(ValueError):
    """Raised when a supplied GitHub repository URL is invalid."""


class RepoNotFoundOrPrivateError(Exception):
    """Raised when a repository does not exist or is private."""


class GitHubRateLimitError(Exception):
    """Raised when the GitHub API rate limit is exceeded."""


class GitHubServiceError(Exception):
    """Raised when an unexpected GitHub API error occurs."""


def is_sensitive_path(path: str) -> bool:
    """Return True if a repository file path may contain secrets or credentials."""
    normalized = path.strip().lower()
    basename = normalized.split("/")[-1]
    if basename == ".env.example" or basename == ".env.sample":
        return False
    if basename in _SENSITIVE_BASENAMES or basename.startswith(".env."):
        return True
    if any(normalized.endswith(suffix) for suffix in _SENSITIVE_SUFFIXES):
        return True
    if "secret" in basename or "credential" in basename:
        return True
    return False


def sanitize_text_for_ai(text: str) -> str:
    """Redact potential secret/token strings before sending context to an AI provider."""
    sanitized = text
    for pattern in _SECRET_PATTERNS:
        sanitized = pattern.sub("[REDACTED_CREDENTIAL]", sanitized)
    return sanitized


class GitHubService:
    """Safe, consolidated, parallelized PyGithub service for public GitHub repositories."""

    def __init__(self, token: Optional[str] = None):
        self._explicit_token = token
        self._client: Optional[Github] = None

    @property
    def client(self) -> Github:
        """Lazily initialize PyGithub client without crashing when GITHUB_TOKEN is empty."""
        if self._client is None:
            token = (
                self._explicit_token
                if self._explicit_token is not None
                else get_settings().github_token
            )
            token = (token or "").strip()
            if token:
                self._client = Github(auth=Auth.Token(token), timeout=15, retry=1)
            else:
                self._client = Github(timeout=15, retry=1)
        return self._client

    def _extract_repo_name(self, repo_url: str) -> str:
        """Validate and extract `owner/repo` from a GitHub URL or shorthand."""
        if not repo_url or not isinstance(repo_url, str):
            raise InvalidRepoURLError("Repository URL cannot be empty.")

        raw = repo_url.strip()
        if any(ch in raw for ch in ("?", "#", " ", "\n", "\r", "\t")):
            if not raw.startswith(("http://", "https://")):
                raise InvalidRepoURLError("Invalid GitHub repository format.")

        if raw.startswith(("http://", "https://")):
            parsed = urlparse(raw)
            host = (parsed.netloc or "").lower()
            if host.startswith("www."):
                host = host[4:]
            if host != "github.com":
                raise InvalidRepoURLError(
                    "Only github.com repository URLs are supported."
                )
            path_parts = [p for p in parsed.path.split("/") if p]
            if len(path_parts) < 2:
                raise InvalidRepoURLError(
                    "Invalid GitHub URL. Expected https://github.com/owner/repository."
                )
            owner, repo = path_parts[0], path_parts[1]
        else:
            if "://" in raw or ":" in raw:
                raise InvalidRepoURLError(
                    "Invalid GitHub repository URL. Expected https://github.com/owner/repository."
                )
            cleaned = raw.strip("/")
            parts = cleaned.split("/")
            if len(parts) != 2:
                raise InvalidRepoURLError(
                    "Invalid repository format. Use https://github.com/owner/repository or owner/repository."
                )
            owner, repo = parts[0], parts[1]

        if repo.endswith(".git"):
            repo = repo[:-4]

        if (
            not _OWNER_RE.match(owner)
            or not _REPO_RE.match(repo)
            or repo in (".", "..")
        ):
            raise InvalidRepoURLError(
                "Invalid GitHub owner or repository name."
            )

        return f"{owner}/{repo}"

    def _get_public_repo(self, repo_url: str):
        """Fetch a repository from GitHub and enforce public-only access."""
        repo_name = self._extract_repo_name(repo_url)
        try:
            repo = self.client.get_repo(repo_name)
        except RateLimitExceededException as exc:
            raise GitHubRateLimitError(
                "GitHub API rate limit reached. Please try again later."
            ) from exc
        except GithubException as exc:
            if exc.status == 404:
                raise RepoNotFoundOrPrivateError(
                    "Repository not found or is private. Only public GitHub repositories are supported."
                ) from exc
            if exc.status in (403, 429):
                raise GitHubRateLimitError(
                    "GitHub API rate limit or access restriction encountered."
                ) from exc
            raise GitHubServiceError("Failed to fetch repository metadata from GitHub.") from exc
        except InvalidRepoURLError:
            raise
        except Exception as exc:
            logger.exception("Unexpected error fetching repository %s", repo_name)
            raise GitHubServiceError("Unable to reach GitHub API.") from exc

        is_private = bool(getattr(repo, "private", False))
        visibility = str(getattr(repo, "visibility", "public") or "public").lower()
        if is_private or visibility == "private":
            raise RepoNotFoundOrPrivateError(
                "Repository not found or is private. Only public GitHub repositories are supported."
            )

        return repo

    @staticmethod
    def _should_ignore_tree_path(path: str) -> bool:
        lower = path.lower()
        return any(
            lower.startswith(ignored) or f"/{ignored}" in lower
            for ignored in _IGNORED_DIRS
        )

    def _read_repo_file(self, repo, path: str, max_chars: int = 4500) -> str:
        """Safely read and sanitize a non-sensitive text file from GitHub."""
        if is_sensitive_path(path):
            return ""
        try:
            file_obj = repo.get_contents(path)
            if isinstance(file_obj, list):
                return ""
            raw = file_obj.decoded_content.decode("utf-8", errors="replace")
            return sanitize_text_for_ai(raw[:max_chars])
        except Exception:
            return ""

    @staticmethod
    def _prioritize_manifest_paths(paths: List[str], target_names: Tuple[str, ...]) -> List[str]:
        """Find primary manifest files, skipping examples/tests/docs unless no primary exists."""
        all_matches = [
            p for p in paths
            if p.split("/")[-1].lower() in target_names and not is_sensitive_path(p)
        ]
        primary_matches = [
            p for p in all_matches
            if not p.lower().startswith(_SECONDARY_MANIFEST_PREFIXES)
        ]
        chosen = primary_matches or all_matches
        chosen.sort(key=lambda p: (p.count("/"), len(p), p))
        return chosen

    @staticmethod
    def _detect_stack_from_manifests(
        languages: List[str],
        all_files: List[str],
        requirements_map: Dict[str, str],
        package_json_map: Dict[str, str],
        pyproject_map: Dict[str, str],
    ) -> dict:
        """Detect frameworks, databases, and tools across root and monorepo manifests."""
        frameworks: List[str] = []
        databases: List[str] = []
        tools: List[str] = []

        files_lower = [f.lower() for f in all_files]

        combined_py = "\n".join(
            list(requirements_map.values()) + list(pyproject_map.values())
        ).lower()

        if combined_py:
            py_framework_rules = [
                ("fastapi", "FastAPI"),
                ("django", "Django"),
                ("flask", "Flask"),
                ("streamlit", "Streamlit"),
                ("tornado", "Tornado"),
                ("starlette", "Starlette"),
            ]
            for needle, label in py_framework_rules:
                if needle in combined_py:
                    frameworks.append(label)

            py_tool_rules = [
                ("sqlalchemy", "SQLAlchemy"),
                ("pydantic", "Pydantic"),
                ("celery", "Celery"),
                ("pytest", "Pytest"),
                ("uvicorn", "Uvicorn"),
                ("jinja2", "Jinja2"),
                ("werkzeug", "Werkzeug"),
                ("click", "Click"),
                ("tensorflow", "TensorFlow"),
                ("torch", "PyTorch"),
                ("pytorch", "PyTorch"),
            ]
            for needle, label in py_tool_rules:
                if needle in combined_py:
                    tools.append(label)

            py_db_rules = [
                ("psycopg2", "PostgreSQL"),
                ("psycopg", "PostgreSQL"),
                ("asyncpg", "PostgreSQL"),
                ("pymysql", "MySQL"),
                ("mysqlclient", "MySQL"),
                ("pymongo", "MongoDB"),
                ("motor", "MongoDB"),
                ("redis", "Redis"),
                ("aiosqlite", "SQLite"),
            ]
            for needle, label in py_db_rules:
                if needle in combined_py:
                    databases.append(label)

        for raw_pkg in package_json_map.values():
            deps: Dict[str, str] = {}
            try:
                parsed = json.loads(raw_pkg)
                if isinstance(parsed, dict):
                    for key in ("dependencies", "devDependencies", "peerDependencies"):
                        section = parsed.get(key)
                        if isinstance(section, dict):
                            deps.update({str(k).lower(): str(v) for k, v in section.items()})
            except Exception:
                lower_pkg = raw_pkg.lower()
                for token in (
                    "react", "next", "vue", "@angular/core", "svelte",
                    "express", "@nestjs/core", "vite", "tailwindcss", "axios",
                    "prisma", "mongoose", "pg", "mysql2", "redis", "ioredis",
                ):
                    if f'"{token}"' in lower_pkg:
                        deps[token] = "*"

            js_framework_rules = [
                ("next", "Next.js"),
                ("react", "React"),
                ("vue", "Vue.js"),
                ("@angular/core", "Angular"),
                ("svelte", "Svelte"),
                ("express", "Express"),
                ("@nestjs/core", "NestJS"),
                ("fastify", "Fastify"),
            ]
            for needle, label in js_framework_rules:
                if needle in deps:
                    frameworks.append(label)

            js_tool_rules = [
                ("vite", "Vite"),
                ("tailwindcss", "Tailwind CSS"),
                ("axios", "Axios"),
                ("prisma", "Prisma"),
                ("typescript", "TypeScript"),
                ("jest", "Jest"),
                ("vitest", "Vitest"),
            ]
            for needle, label in js_tool_rules:
                if needle in deps:
                    tools.append(label)

            js_db_rules = [
                ("pg", "PostgreSQL"),
                ("postgres", "PostgreSQL"),
                ("mysql2", "MySQL"),
                ("mysql", "MySQL"),
                ("mongoose", "MongoDB"),
                ("mongodb", "MongoDB"),
                ("redis", "Redis"),
                ("ioredis", "Redis"),
                ("sqlite3", "SQLite"),
                ("better-sqlite3", "SQLite"),
            ]
            for needle, label in js_db_rules:
                if needle in deps:
                    databases.append(label)

        if any(f.split("/")[-1] in _DOCKER_FILENAMES for f in files_lower):
            tools.append("Docker")

        return {
            "languages": list(dict.fromkeys(languages)),
            "frameworks": list(dict.fromkeys(frameworks)),
            "databases": list(dict.fromkeys(databases)),
            "tools": list(dict.fromkeys(tools)),
        }

    def analyze_repository_full(self, repo_url: str) -> dict:
        """
        Fetch metadata, commit/tree SHA, file tree, manifests, and tech stack
        using parallelized API calls.
        """
        repo = self._get_public_repo(repo_url)
        default_branch = getattr(repo, "default_branch", None) or "main"

        def _fetch_languages():
            try:
                raw_langs = repo.get_languages()
                return {
                    lang: byte_count
                    for lang, byte_count in raw_langs.items()
                    if isinstance(byte_count, (int, float))
                }
            except Exception:
                return {}

        def _fetch_topics():
            try:
                return list(repo.get_topics())
            except Exception:
                return []

        def _fetch_commit_sha():
            try:
                branch = repo.get_branch(default_branch)
                commit = getattr(branch, "commit", None)
                return str(getattr(commit, "sha", "") or "")
            except Exception:
                return ""

        def _fetch_tree():
            try:
                tree = repo.get_git_tree(default_branch, recursive=True)
                blobs = []
                roots = []
                for item in getattr(tree, "tree", []):
                    path = getattr(item, "path", None)
                    if not path:
                        continue
                    if getattr(item, "type", "") == "blob" and not self._should_ignore_tree_path(path):
                        blobs.append(path)
                    if "/" not in path:
                        roots.append(path)
                tree_sha = str(getattr(tree, "sha", "") or "")
                return blobs, roots, tree_sha
            except Exception as exc:
                logger.info("Git tree fallback to root contents for %s: %s", repo.full_name, exc)
                blobs = []
                roots = []
                try:
                    root_contents = repo.get_contents("")
                    if isinstance(root_contents, list):
                        for item in root_contents:
                            if getattr(item, "path", None):
                                roots.append(item.path)
                                if getattr(item, "type", "") == "file":
                                    blobs.append(item.path)
                except Exception:
                    pass
                return blobs, roots, ""

        with ThreadPoolExecutor(max_workers=4) as executor:
            fut_langs = executor.submit(_fetch_languages)
            fut_topics = executor.submit(_fetch_topics)
            fut_commit = executor.submit(_fetch_commit_sha)
            fut_tree = executor.submit(_fetch_tree)

            languages_data = fut_langs.result()
            topics = fut_topics.result()
            real_commit_sha = fut_commit.result()
            all_blob_paths, root_paths, tree_sha = fut_tree.result()

        commit_sha = real_commit_sha or tree_sha

        total_bytes = sum(languages_data.values()) or 1
        language_percentages = {
            lang: round((byte_count / total_bytes) * 100, 1)
            for lang, byte_count in languages_data.items()
        }
        languages_list = list(languages_data.keys())

        # License metadata (prefer concise SPDX ID when valid for clean badges)
        license_name = "Not specified"
        license_spdx = ""
        try:
            if repo.license:
                license_name = getattr(repo.license, "name", None) or "Not specified"
                spdx = getattr(repo.license, "spdx_id", None) or ""
                if spdx and spdx.upper() != "NOASSERTION":
                    license_spdx = spdx
        except Exception:
            pass

        visible_files = [p for p in all_blob_paths if not is_sensitive_path(p)]
        file_count = len(all_blob_paths) if all_blob_paths else len(root_paths)

        # Select manifests to fetch (max 2 per category, primary dirs first)
        readme_candidates = self._prioritize_manifest_paths(
            visible_files, ("readme.md", "readme.txt", "readme.rst")
        )[:1]
        req_paths = self._prioritize_manifest_paths(visible_files, ("requirements.txt",))[:2]
        pyproject_paths = self._prioritize_manifest_paths(visible_files, ("pyproject.toml",))[:2]
        pkg_paths = self._prioritize_manifest_paths(visible_files, ("package.json",))[:2]
        go_mod_paths = self._prioritize_manifest_paths(visible_files, ("go.mod",))[:1]
        cargo_paths = self._prioritize_manifest_paths(visible_files, ("cargo.toml",))[:1]
        pom_paths = self._prioritize_manifest_paths(visible_files, ("pom.xml",))[:1]
        gradle_paths = self._prioritize_manifest_paths(
            visible_files, ("build.gradle", "build.gradle.kts")
        )[:1]

        main_candidates = [
            "app/main.py",
            "backend/app/main.py",
            "main.py",
            "app.py",
            "server.py",
            "run.py",
            "src/main.py",
            "src/app.py",
            "index.js",
            "app.js",
            "server.js",
            "src/App.jsx",
            "src/App.tsx",
            "frontend/src/App.jsx",
            "main.go",
        ]
        visible_lookup = {p.lower(): p for p in visible_files}
        chosen_main_path = ""
        for candidate in main_candidates:
            actual_path = visible_lookup.get(candidate.lower())
            if actual_path:
                chosen_main_path = actual_path
                break

        # Fetch all selected text files concurrently
        paths_to_read: Dict[str, int] = {}
        for p in readme_candidates:
            paths_to_read[p] = 2500
        for p in req_paths:
            paths_to_read[p] = 2500
        for p in pyproject_paths:
            paths_to_read[p] = 3000
        for p in pkg_paths:
            paths_to_read[p] = 4000
        if chosen_main_path:
            paths_to_read[chosen_main_path] = 1800

        file_contents: Dict[str, str] = {}
        if paths_to_read:
            with ThreadPoolExecutor(max_workers=4) as executor:
                futures = {
                    path: executor.submit(self._read_repo_file, repo, path, limit)
                    for path, limit in paths_to_read.items()
                }
                for path, fut in futures.items():
                    content = fut.result()
                    if content:
                        file_contents[path] = content

        existing_readme = next(
            (file_contents[p] for p in readme_candidates if p in file_contents),
            "",
        )
        requirements_map = {p: file_contents[p] for p in req_paths if p in file_contents}
        pyproject_map = {p: file_contents[p] for p in pyproject_paths if p in file_contents}
        package_json_map = {p: file_contents[p] for p in pkg_paths if p in file_contents}
        main_file_name = chosen_main_path if chosen_main_path in file_contents else ""
        main_file_content = file_contents.get(main_file_name, "")

        dependencies_files: List[str] = []
        dependencies_files.extend(req_paths)
        dependencies_files.extend(pyproject_paths)
        dependencies_files.extend(pkg_paths)
        dependencies_files.extend(go_mod_paths)
        dependencies_files.extend(cargo_paths)
        dependencies_files.extend(pom_paths)
        dependencies_files.extend(gradle_paths)

        tech_stack = self._detect_stack_from_manifests(
            languages=languages_list,
            all_files=visible_files,
            requirements_map=requirements_map,
            package_json_map=package_json_map,
            pyproject_map=pyproject_map,
        )

        has_docker = any(
            p.split("/")[-1].lower() in _DOCKER_FILENAMES for p in visible_files
        )

        repo_info = {
            "name": repo.name,
            "full_name": repo.full_name,
            "url": repo.html_url,
            "description": repo.description or "",
            "primary_language": repo.language or "",
            "languages": languages_list,
            "stars": repo.stargazers_count,
            "forks": repo.forks_count,
            "watchers": repo.watchers_count,
            "open_issues": repo.open_issues_count,
            "license": license_name,
            "license_spdx": license_spdx,
            "last_updated": repo.updated_at.strftime("%B %d, %Y") if repo.updated_at else "",
            "created_at": repo.created_at.strftime("%B %Y") if repo.created_at else "",
            "commit_sha": commit_sha,
            "tree_sha": tree_sha,
        }

        repo_context = {
            **repo_info,
            "contributors": 1,
            "language_percentages": language_percentages,
            "topics": topics,
            "default_branch": default_branch,
            "existing_readme": existing_readme,
            "requirements": "\n\n".join(
                f"# {path}\n{txt}" for path, txt in requirements_map.items()
            ),
            "requirements_files": requirements_map,
            "pyproject_files": pyproject_map,
            "package_json": next(iter(package_json_map.values()), ""),
            "package_json_files": package_json_map,
            "dependencies_files": dependencies_files,
            "main_file_name": main_file_name,
            "main_file_content": main_file_content,
            "all_files": visible_files[:60],
            "file_count": file_count,
            "has_docker": has_docker,
            "tech_stack": tech_stack,
        }

        return {
            "repo_info": repo_info,
            "tech_stack": tech_stack,
            "repo_context": repo_context,
            "file_count": file_count,
            "commit_sha": commit_sha,
        }

    # ------------------------------------------------------------------
    # Backward-compatible wrappers
    # ------------------------------------------------------------------

    def get_repository(self, repo_url: str) -> dict:
        repo = self._get_public_repo(repo_url)
        raw_langs = repo.get_languages()
        languages = [
            lang
            for lang, byte_count in raw_langs.items()
            if isinstance(byte_count, (int, float))
        ]
        return {
            "name": repo.name,
            "full_name": repo.full_name,
            "url": repo.html_url,
            "description": repo.description or "",
            "primary_language": repo.language or "",
            "languages": languages,
            "stars": repo.stargazers_count,
            "forks": repo.forks_count,
        }

    def get_repository_structure(self, repo_url: str) -> List[dict]:
        analysis = self.analyze_repository_full(repo_url)
        return [
            {"path": p, "type": "file", "name": p.split("/")[-1]}
            for p in analysis["repo_context"]["all_files"]
        ]

    def get_repository_context(self, repo_url: str) -> dict:
        return self.analyze_repository_full(repo_url)["repo_context"]

    def detect_tech_stack(self, repo_url: str) -> dict:
        return self.analyze_repository_full(repo_url)["tech_stack"]

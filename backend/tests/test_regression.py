import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
import yaml
from fastapi.testclient import TestClient
from openai import APITimeoutError, RateLimitError

# Ensure isolated test environment BEFORE importing app modules
TEST_DB_PATH = Path("/tmp/devonboard_pytest_regression.db")
if TEST_DB_PATH.exists():
    TEST_DB_PATH.unlink()

os.environ["DATABASE_URL"] = f"sqlite:///{TEST_DB_PATH}"
os.environ["SECRET_KEY"] = "pytest-regression-secret-key"
os.environ["GITHUB_TOKEN"] = ""
os.environ["OPENROUTER_API_KEY"] = ""
os.environ["DEBUG"] = "False"
os.environ["RATE_LIMIT_GENERATE_MAX"] = "3"
os.environ["RATE_LIMIT_ANALYZE_MAX"] = "5"
os.environ["RATE_LIMIT_WINDOW_SECONDS"] = "3600"

BACKEND_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = BACKEND_DIR.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.config import Settings, get_settings  # noqa: E402
from app.database import SessionLocal, init_db  # noqa: E402
from app.main import app  # noqa: E402
from app.models.doc_cache import DocCache  # noqa: E402
from app.models.rate_limit import RateLimitBucket  # noqa: E402
from app.models.repository import Repository  # noqa: E402
from app.services.ai_service import AIService  # noqa: E402
from app.services.github_service import (  # noqa: E402
    GitHubService,
    InvalidRepoURLError,
    is_sensitive_path,
    sanitize_text_for_ai,
)
from app.services.script_generator import ScriptGenerator  # noqa: E402
from app.api import docs as docs_module  # noqa: E402
from app.api import repos as repos_module  # noqa: E402


@pytest.fixture(autouse=True)
def clean_db():
    """Ensure clean DB state before each test."""
    init_db()
    db = SessionLocal()
    try:
        db.query(DocCache).delete()
        db.query(RateLimitBucket).delete()
        db.query(Repository).delete()
        db.commit()
    finally:
        db.close()
    # Reset lazy singletons so each test controls credentials cleanly
    docs_module.ai_service._client = None
    docs_module.github_service._client = None
    repos_module.github_service._client = None
    yield


def _make_tree_blob(path: str):
    return SimpleNamespace(path=path, type="blob")


def _make_content_file(path: str, text: str):
    m = MagicMock()
    m.path = path
    m.name = path.split("/")[-1]
    m.type = "file"
    m.decoded_content = text.encode("utf-8")
    return m


def _build_mock_monorepo(private: bool = False):
    repo = MagicMock()
    repo.name = "DevOnboard"
    repo.full_name = "octocat/DevOnboard"
    repo.html_url = "https://github.com/octocat/DevOnboard"
    repo.description = "Monorepo portfolio project"
    repo.language = "Python"
    repo.stargazers_count = 120
    repo.forks_count = 14
    repo.watchers_count = 20
    repo.open_issues_count = 1
    repo.default_branch = "main"
    repo.private = private
    repo.visibility = "private" if private else "public"
    repo.created_at = None
    repo.updated_at = None
    repo.license = SimpleNamespace(name="MIT License")
    repo.get_languages.return_value = {"Python": 15000, "JavaScript": 10000}
    repo.get_topics.return_value = ["fastapi", "react", "postgresql"]

    tree_items = [
        _make_tree_blob("README.md"),
        _make_tree_blob("backend/.env"),
        _make_tree_blob("backend/requirements.txt"),
        _make_tree_blob("backend/app/main.py"),
        _make_tree_blob("frontend/package.json"),
        _make_tree_blob("frontend/src/App.jsx"),
        _make_tree_blob("Dockerfile"),
    ]
    repo.get_git_tree.return_value = SimpleNamespace(tree=tree_items, sha="tree_sha_mock")
    repo.get_branch.return_value = SimpleNamespace(commit=SimpleNamespace(sha="commit_sha_mock"))

    contents_map = {
        "README.md": _make_content_file("README.md", "# DevOnboard\nDemo repo.\nGITHUB_TOKEN=ghp_1234567890abcdefghij123456"),
        "backend/requirements.txt": _make_content_file(
            "backend/requirements.txt",
            "fastapi==0.115.0\nsqlalchemy==2.0.35\npsycopg2-binary==2.9.10\n",
        ),
        "backend/app/main.py": _make_content_file(
            "backend/app/main.py",
            "from fastapi import FastAPI\napp = FastAPI()\n",
        ),
        "frontend/package.json": _make_content_file(
            "frontend/package.json",
            json.dumps({
                "name": "frontend",
                "scripts": {"dev": "vite", "build": "vite build"},
                "dependencies": {"react": "^19.0.0", "axios": "^1.7.0"},
                "devDependencies": {"vite": "^6.0.0", "tailwindcss": "^3.4.0"},
            }),
        ),
        "backend/.env": _make_content_file("backend/.env", "OPENROUTER_API_KEY=sk-or-v1-secret1234567890abcdef"),
    }

    def fake_get_contents(path):
        if path in contents_map:
            return contents_map[path]
        raise Exception(f"Missing {path}")

    repo.get_contents.side_effect = fake_get_contents
    return repo


def test_backend_imports_and_settings_defaults():
    """Settings should initialize cleanly without .env and normalize postgres:// URLs."""
    s = Settings(database_url="postgres://user:pass@host/db", _env_file=None)
    assert s.database_url == "postgresql://user:pass@host/db"
    assert s.secret_key
    assert s.openrouter_model == "openrouter/free"

    # Lazy clients must not crash when credentials are empty
    gh = GitHubService(token="")
    assert gh.client is not None
    ai = AIService(api_key="")
    assert ai is not None


def test_health_and_disabled_debug_routes():
    client = TestClient(app)
    assert client.get("/").status_code == 200
    assert client.get("/health").json() == {"status": "healthy"}
    assert client.get("/openapi.json").status_code == 200
    assert client.get("/docs").status_code == 200
    # Debug test endpoints must be disabled when DEBUG=False
    assert client.get("/api/docs/test").status_code == 404
    assert client.get("/api/repos/test").status_code == 404


def test_url_validation():
    gh = GitHubService(token="")
    assert gh._extract_repo_name("https://github.com/facebook/react") == "facebook/react"
    assert gh._extract_repo_name("https://github.com/facebook/react.git") == "facebook/react"
    assert gh._extract_repo_name("https://github.com/facebook/react/tree/main") == "facebook/react"
    assert gh._extract_repo_name("facebook/react") == "facebook/react"

    for bad in [
        "",
        "https://gitlab.com/user/repo",
        "https://github.com/onlyowner",
        "https://github.com/../secret",
        "not-a-repo",
        "a/b/c",
    ]:
        with pytest.raises(InvalidRepoURLError):
            gh._extract_repo_name(bad)


def test_sensitive_path_and_secret_redaction():
    assert is_sensitive_path("backend/.env") is True
    assert is_sensitive_path(".env.production") is True
    assert is_sensitive_path("certs/server.key") is True
    assert is_sensitive_path("backend/.env.example") is False

    raw = "OPENROUTER_API_KEY=sk-or-v1-abcdefghijklmnop1234567890 GITHUB=ghp_1234567890abcdefghij1234"
    redacted = sanitize_text_for_ai(raw)
    assert "sk-or-v1-" not in redacted
    assert "ghp_" not in redacted
    assert "[REDACTED_CREDENTIAL]" in redacted


def test_missing_openrouter_key_returns_503():
    client = TestClient(app)
    mock_repo = _build_mock_monorepo(private=False)

    with patch.object(docs_module.github_service, "_get_public_repo", return_value=mock_repo):
        resp = client.post(
            "/api/docs/generate-complete",
            json={"repo_url": "https://github.com/octocat/DevOnboard"},
        )
    assert resp.status_code == 503
    assert "AI service is not configured" in resp.json()["detail"]


def test_private_repository_rejected():
    client = TestClient(app)
    private_repo = _build_mock_monorepo(private=True)

    with patch.object(docs_module.github_service.client, "get_repo", return_value=private_repo):
        resp = client.post(
            "/api/docs/generate-complete",
            json={"repo_url": "https://github.com/octocat/DevOnboard"},
        )
    assert resp.status_code == 404
    assert "public GitHub repositories" in resp.json()["detail"]


def test_monorepo_detection_and_complete_generation_and_session_isolation():
    client_a = TestClient(app)
    client_b = TestClient(app)
    mock_repo = _build_mock_monorepo(private=False)

    fake_ai_reply = """===README===
# DevOnboard

Monorepo onboarding tool.

## Contributing
Welcome.

===SETUP===
## Prerequisites
- Python 3.12+
- Node.js 20+

===ARCHITECTURE===
## Overview
FastAPI backend and React Vite frontend.
"""
    fake_completion = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=fake_ai_reply))]
    )

    with patch.object(docs_module.github_service.client, "get_repo", return_value=mock_repo), \
         patch.object(
             docs_module.ai_service,
             "_client",
             MagicMock(chat=MagicMock(completions=MagicMock(create=MagicMock(return_value=fake_completion)))),
         ):
        resp = client_a.post(
            "/api/docs/generate-complete",
            json={"repo_url": "https://github.com/octocat/DevOnboard"},
        )

    assert resp.status_code == 200
    data = resp.json()
    assert data["success"] is True
    assert data["repository"]["file_count"] == 7
    assert "FastAPI" in data["repository"]["frameworks"]
    assert "React" in data["repository"]["frameworks"]
    assert "PostgreSQL" in data["repository"]["databases"]
    assert "Docker" in data["repository"]["tools"]
    assert "ghp_" not in data["documentation"]["readme"]

    # Both backend and frontend manifests must appear in Bash and PowerShell scripts
    bash = data["scripts"]["bash"]
    ps = data["scripts"]["powershell"]
    assert "backend/requirements.txt" in bash
    assert "npm --prefix \"frontend\" install" in bash
    assert "backend\\requirements.txt" in ps
    assert "Push-Location \"frontend\"" in ps

    # Docker Compose must be valid YAML with unique backend/frontend services and valid env mapping
    parsed_compose = yaml.safe_load(data["scripts"]["docker_compose"])
    assert "services" in parsed_compose
    assert set(parsed_compose["services"].keys()) == {"backend", "frontend", "db"}
    assert parsed_compose["services"]["db"]["environment"]["POSTGRES_DB"] == "app"

    # Session A can list and retrieve its own repository docs
    list_a = client_a.get("/api/repos/list")
    assert list_a.status_code == 200
    assert list_a.json()["count"] == 1
    saved_a = client_a.get("/api/docs/repo/octocat/DevOnboard")
    assert saved_a.status_code == 200
    assert saved_a.json()["documentation"]["readme"] == data["documentation"]["readme"]

    # Session B MUST NOT access Session A's history or docs
    list_b = client_b.get("/api/repos/list")
    assert list_b.status_code == 200
    assert list_b.json()["count"] == 0
    saved_b = client_b.get("/api/docs/repo/octocat/DevOnboard")
    assert saved_b.status_code == 404


def test_ai_failures_never_return_null_success():
    client = TestClient(app)
    mock_repo = _build_mock_monorepo(private=False)

    # 1. RateLimitError -> 429
    rate_err = RateLimitError("429", response=MagicMock(status_code=429), body=None)
    with patch.object(docs_module.github_service.client, "get_repo", return_value=mock_repo), \
         patch.object(
             docs_module.ai_service,
             "_client",
             MagicMock(chat=MagicMock(completions=MagicMock(create=MagicMock(side_effect=rate_err)))),
         ), \
         patch("app.services.ai_service.time.sleep", return_value=None):
        resp = client.post(
            "/api/docs/generate-complete",
            json={"repo_url": "https://github.com/octocat/DevOnboard"},
        )
    assert resp.status_code == 429

    # 2. APITimeoutError -> 504
    timeout_err = APITimeoutError(request=MagicMock())
    with patch.object(docs_module.github_service.client, "get_repo", return_value=mock_repo), \
         patch.object(
             docs_module.ai_service,
             "_client",
             MagicMock(chat=MagicMock(completions=MagicMock(create=MagicMock(side_effect=timeout_err)))),
         ), \
         patch("app.services.ai_service.time.sleep", return_value=None):
        resp = client.post(
            "/api/docs/generate-complete",
            json={"repo_url": "https://github.com/octocat/DevOnboard"},
        )
    assert resp.status_code == 504

    # 3. Empty AI response -> 502
    empty_completion = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=""))])
    with patch.object(docs_module.github_service.client, "get_repo", return_value=mock_repo), \
         patch.object(
             docs_module.ai_service,
             "_client",
             MagicMock(chat=MagicMock(completions=MagicMock(create=MagicMock(return_value=empty_completion)))),
         ):
        resp = client.post(
            "/api/docs/generate-complete",
            json={"repo_url": "https://github.com/octocat/DevOnboard"},
        )
    assert resp.status_code == 502


def test_persistent_rate_limiting():
    client = TestClient(app)
    mock_repo = _build_mock_monorepo(private=False)
    fake_completion = SimpleNamespace(
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(
                    content="===README===\n# Demo\nValid readme content for testing.\n===SETUP===\n## Setup\nRun it.\n===ARCHITECTURE===\n## Arch\nSimple."
                )
            )
        ]
    )

    with patch.object(docs_module.github_service.client, "get_repo", return_value=mock_repo), \
         patch.object(
             docs_module.ai_service,
             "_client",
             MagicMock(chat=MagicMock(completions=MagicMock(create=MagicMock(return_value=fake_completion)))),
         ):
        # RATE_LIMIT_GENERATE_MAX is 3 in test config
        for _ in range(3):
            r = client.post(
                "/api/docs/generate-complete",
                json={"repo_url": "https://github.com/octocat/DevOnboard"},
            )
            assert r.status_code == 200

        blocked = client.post(
            "/api/docs/generate-complete",
            json={"repo_url": "https://github.com/octocat/DevOnboard"},
        )
        assert blocked.status_code == 429
        assert "Retry-After" in blocked.headers


def test_docker_compose_yaml_single_and_multi_stack():
    sg = ScriptGenerator()
    for langs, fws, dbs in [
        (["Python"], ["FastAPI"], ["PostgreSQL"]),
        (["JavaScript"], ["React"], ["MongoDB"]),
        (["Python", "TypeScript"], ["FastAPI", "React"], ["MySQL"]),
    ]:
        yml_text = sg.generate_docker_compose("demo", langs, fws, has_database=True, databases=dbs)
        parsed = yaml.safe_load(yml_text)
        assert "services" in parsed
        assert len(parsed["services"]) >= 2


    # Also verify shields.io badge sanitization and commit-SHA caching
    assert docs_module.inject_repo_stats("# Test\n", {"stars": 1, "forks": 0, "primary_language": "", "license": "Not specified"}).count("img.shields.io/badge/") == 2
    assert "BSD--3--Clause" in docs_module.inject_repo_stats(
        "# Flask\n![Bad](https://img.shields.io/badge/broken-404-red)",
        {"stars": 10, "forks": 2, "primary_language": "Python", "license": 'BSD 3-Clause "New" or "Revised" License', "license_spdx": "BSD-3-Clause"},
    )
    assert "broken-404-red" not in docs_module.inject_repo_stats(
        "# Flask\n![Bad](https://img.shields.io/badge/broken-404-red)",
        {"stars": 10, "forks": 2, "primary_language": "Python", "license": "MIT", "license_spdx": "MIT"},
    )


def test_commit_sha_cache_hit_and_session_isolation():
    client_a = TestClient(app)
    client_b = TestClient(app)
    mock_repo = _build_mock_monorepo(private=False)
    mock_repo.get_branch.return_value = SimpleNamespace(commit=SimpleNamespace(sha="abc123commitsha"))

    fake_completion = SimpleNamespace(
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(
                    content="===README===\n# Cached Repo\n\nVerified readme content for commit-SHA caching test.\n===SETUP===\n## Setup\nSteps.\n===ARCHITECTURE===\n## Arch\nOverview."
                )
            )
        ]
    )
    ai_create_mock = MagicMock(return_value=fake_completion)

    with patch.object(docs_module.github_service.client, "get_repo", return_value=mock_repo), \
         patch.object(
             docs_module.ai_service,
             "_client",
             MagicMock(chat=MagicMock(completions=MagicMock(create=ai_create_mock))),
         ):
        r1 = client_a.post("/api/docs/generate-complete", json={"repo_url": "https://github.com/octocat/DevOnboard"})
        assert r1.status_code == 200
        assert r1.json()["cached"] is False
        assert ai_create_mock.call_count == 1

        # Second request from Session B at same commit SHA must hit cache without calling AI again
        r2 = client_b.post("/api/docs/generate-complete", json={"repo_url": "https://github.com/octocat/DevOnboard"})
        assert r2.status_code == 200
        assert r2.json()["cached"] is True
        assert ai_create_mock.call_count == 1

        # Both sessions own their own Repository history row
        assert client_a.get("/api/repos/list").json()["count"] == 1
        assert client_b.get("/api/repos/list").json()["count"] == 1

        # New commit SHA must bypass stale cache and invoke AI
        mock_repo.get_branch.return_value = SimpleNamespace(commit=SimpleNamespace(sha="def456newsha"))
        r3 = client_b.post("/api/docs/generate-complete", json={"repo_url": "https://github.com/octocat/DevOnboard"})
        assert r3.status_code == 200
        assert r3.json()["cached"] is False
        assert ai_create_mock.call_count == 2


def test_vercel_json_services_and_rewrites():
    vercel_cfg = json.loads((REPO_ROOT / "vercel.json").read_text(encoding="utf-8"))
    assert "services" in vercel_cfg
    assert "frontend" in vercel_cfg["services"]
    assert "backend" in vercel_cfg["services"]
    assert vercel_cfg["services"]["frontend"]["framework"] == "vite"
    assert vercel_cfg["services"]["backend"]["framework"] == "fastapi"
    assert vercel_cfg["services"]["backend"]["entrypoint"] == "app.main:app"

    rewrites = vercel_cfg["rewrites"]
    sources = [r["source"] for r in rewrites]
    assert "/api/(.*)" in sources
    assert "/health" in sources
    assert "/docs" in sources
    assert "/openapi.json" in sources
    assert sources[-1] == "/(.*)"
    assert rewrites[-1]["destination"] == {"service": "frontend"}

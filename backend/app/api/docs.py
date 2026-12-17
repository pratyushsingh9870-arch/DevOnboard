from datetime import datetime, timezone
import logging
import re
import time
from typing import Dict, Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from ..config import get_settings
from ..database import get_db
from ..models.doc_cache import DocCache
from ..models.documentation import Documentation
from ..models.repository import Repository
from ..security import (
    get_or_create_session,
    get_verified_session_id,
    rate_limit_analyze,
    rate_limit_generate,
)
from ..services.ai_service import (
    AIConfigurationError,
    AIRateLimitError,
    AIService,
    AIServiceError,
    AITimeoutError,
)
from ..services.github_service import (
    GitHubRateLimitError,
    GitHubService,
    GitHubServiceError,
    InvalidRepoURLError,
    RepoNotFoundOrPrivateError,
)
from ..services.script_generator import ScriptGenerator

logger = logging.getLogger(__name__)

GENERATION_VERSION = "v2"

router = APIRouter(
    prefix="/api/docs",
    tags=["documentation"],
)

ai_service = AIService()
github_service = GitHubService()
script_generator = ScriptGenerator()

_EXTERNAL_BADGE_LINK_RE = re.compile(
    r"\[!\[[^\]]*\]\(https?://[^)]+\)\]\([^)]+\)",
    re.IGNORECASE,
)
_EXTERNAL_BADGE_IMG_RE = re.compile(
    r"!\[[^\]]*\]\(https?://(?:img\.shields\.io|badge\.fury\.io|codecov\.io|github\.com/[^)]+/workflows)[^)]*\)",
    re.IGNORECASE,
)


class GenerateDocsRequest(BaseModel):
    repo_url: str = Field(..., min_length=1, max_length=300)


class ScriptResponse(BaseModel):
    success: bool
    bash_script: Optional[str] = None
    powershell_script: Optional[str] = None
    docker_compose: Optional[str] = None
    error: Optional[str] = None


class CompleteOnboardingResponse(BaseModel):
    success: bool
    documentation: Optional[Dict] = None
    scripts: Optional[Dict] = None
    repository: Optional[Dict] = None
    cached: bool = False
    generation_time_seconds: Optional[float] = None
    timings: Optional[Dict] = None
    error: Optional[str] = None


def _encode_shields_segment(text: str) -> str:
    """
    Encode a text segment per shields.io static badge specification:
    - `-` -> `--`
    - `_` -> `__`
    - space -> `_`
    - URL-encode remaining special characters safely.
    """
    cleaned = str(text).strip()
    cleaned = cleaned.replace("-", "--").replace("_", "__").replace(" ", "_")
    return quote(cleaned, safe="_")


def _build_shields_badge(alt: str, label: str, message: str, color: str) -> str:
    encoded_label = _encode_shields_segment(label)
    encoded_message = _encode_shields_segment(message)
    return (
        f"![{alt}](https://img.shields.io/badge/"
        f"{encoded_label}-{encoded_message}-{color}?style=flat-square)"
    )


def strip_unverified_badges(readme: str) -> str:
    """Remove any AI-generated or external unverified badge URLs from README."""
    cleaned = _EXTERNAL_BADGE_LINK_RE.sub("", readme)
    cleaned = _EXTERNAL_BADGE_IMG_RE.sub("", cleaned)
    # Collapse excessive blank lines left after badge removal
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


def inject_repo_stats(readme: str, repo_context: dict) -> str:
    """Inject verified shields.io badges and repository statistics into README."""
    readme = strip_unverified_badges(readme)

    stars = repo_context.get("stars")
    forks = repo_context.get("forks")
    watchers = repo_context.get("watchers", 0)
    contributors = repo_context.get("contributors", 1)
    license_spdx = (repo_context.get("license_spdx") or "").strip()
    license_name = (repo_context.get("license") or "").strip()
    updated = repo_context.get("last_updated") or "N/A"
    primary_language = (repo_context.get("primary_language") or "").strip()

    badge_items = []
    if isinstance(stars, int):
        badge_items.append(_build_shields_badge("Stars", "stars", f"{stars:,}", "yellow"))
    if isinstance(forks, int):
        badge_items.append(_build_shields_badge("Forks", "forks", f"{forks:,}", "blue"))
    if primary_language and primary_language.lower() != "unknown":
        badge_items.append(_build_shields_badge("Language", "language", primary_language, "green"))

    badge_license = license_spdx or license_name
    if badge_license and badge_license.lower() not in ("not specified", "none", "noassertion"):
        badge_items.append(_build_shields_badge("License", "license", badge_license, "orange"))

    badges = " ".join(badge_items)

    stats_table = (
        "\n## Repository Stats\n\n"
        "| Metric | Value |\n"
        "|--------|-------|\n"
        f"| Stars | {stars if isinstance(stars, int) else 0:,} |\n"
        f"| Forks | {forks if isinstance(forks, int) else 0:,} |\n"
        f"| Watchers | {watchers:,} |\n"
        f"| Contributors | {contributors} |\n"
        f"| License | {license_name or 'Not specified'} |\n"
        f"| Last Updated | {updated} |\n\n"
    )

    if badges:
        lines = readme.split("\n")
        inserted = False
        for i, line in enumerate(lines):
            if line.startswith("# "):
                lines.insert(i + 1, "\n" + badges + "\n")
                inserted = True
                break
        if not inserted:
            lines.insert(0, badges + "\n")
        readme = "\n".join(lines)

    if "Repository Stats" not in readme:
        for heading in ("## 🤝 Contributing", "## Contributing"):
            if heading in readme:
                readme = readme.replace(heading, stats_table + heading, 1)
                break
        else:
            readme += "\n" + stats_table

    return readme


def has_docker_evidence(repo_context: dict) -> bool:
    """Determine whether the repository contains Docker configuration files."""
    if repo_context.get("has_docker"):
        return True
    docker_files = {
        "dockerfile",
        "docker-compose.yml",
        "docker-compose.yaml",
        "compose.yml",
        "compose.yaml",
    }
    for file in repo_context.get("all_files", []):
        basename = str(file).strip().lower().split("/")[-1]
        if basename in docker_files:
            return True
    return False


def _raise_for_upstream_error(exc: Exception) -> None:
    """Map domain exceptions to clean HTTP responses without leaking internals."""
    if isinstance(exc, InvalidRepoURLError):
        raise HTTPException(status_code=400, detail=str(exc))
    if isinstance(exc, RepoNotFoundOrPrivateError):
        raise HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, (GitHubRateLimitError, AIRateLimitError)):
        raise HTTPException(status_code=429, detail=str(exc))
    if isinstance(exc, AIConfigurationError):
        raise HTTPException(status_code=503, detail=str(exc))
    if isinstance(exc, AITimeoutError):
        raise HTTPException(status_code=504, detail=str(exc))
    if isinstance(exc, (GitHubServiceError, AIServiceError)):
        raise HTTPException(status_code=502, detail=str(exc))
    logger.exception("Unhandled error in docs endpoint")
    raise HTTPException(status_code=500, detail="An unexpected server error occurred.")


@router.get("/test")
def test_ai():
    """Debug-only AI connectivity check (disabled in production)."""
    if not get_settings().debug:
        raise HTTPException(status_code=404, detail="Not found")
    try:
        if ai_service.test_connection():
            return {
                "status": "success",
                "message": "OpenRouter AI connected successfully",
                "model": ai_service.model,
            }
        return {"status": "error", "message": "Could not connect to OpenRouter AI"}
    except Exception as exc:
        return {"status": "error", "message": str(exc)}


@router.post(
    "/generate-complete",
    response_model=CompleteOnboardingResponse,
    dependencies=[Depends(rate_limit_generate)],
)
def generate_complete_onboarding(
    payload: GenerateDocsRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
):
    """Analyze a public GitHub repository and generate complete onboarding docs and scripts."""
    req_start = time.perf_counter()
    try:
        session_id = get_or_create_session(request, response)

        gh_start = time.perf_counter()
        analysis = github_service.analyze_repository_full(payload.repo_url)
        github_ms = round((time.perf_counter() - gh_start) * 1000, 1)

        repo_info = analysis["repo_info"]
        tech_stack = analysis["tech_stack"]
        repo_context = analysis["repo_context"]
        file_count = analysis["file_count"]
        commit_sha = analysis.get("commit_sha") or ""
        docker_detected = has_docker_evidence(repo_context)

        cache_key = (
            f"{repo_info['full_name'].lower()}@{commit_sha}@{GENERATION_VERSION}"
            if commit_sha
            else ""
        )

        cached = False
        readme = ""
        setup_guide = ""
        architecture = ""
        ai_ms = 0.0

        # Check public commit-SHA cache before invoking OpenRouter
        if cache_key:
            try:
                cached_entry = (
                    db.query(DocCache)
                    .filter(DocCache.cache_key == cache_key)
                    .first()
                )
                if (
                    cached_entry
                    and cached_entry.readme
                    and cached_entry.setup_guide
                    and cached_entry.architecture
                ):
                    cached = True
                    readme = cached_entry.readme
                    setup_guide = cached_entry.setup_guide
                    architecture = cached_entry.architecture
            except SQLAlchemyError as cache_err:
                logger.warning("DocCache lookup failed (continuing): %s", cache_err)
                try:
                    db.rollback()
                except Exception:
                    pass

        if not cached:
            ai_start = time.perf_counter()
            all_docs = ai_service.generate_all_docs(repo_context)
            ai_ms = round((time.perf_counter() - ai_start) * 1000, 1)

            readme = (all_docs.get("readme") or "").strip()
            setup_guide = (all_docs.get("setup_guide") or "").strip()
            architecture = (all_docs.get("architecture") or "").strip()

            if not readme or not setup_guide or not architecture:
                raise AIServiceError(
                    "Generated documentation was incomplete. Please try again."
                )

            readme = inject_repo_stats(readme, repo_context)

            # Store in public commit-SHA cache
            if cache_key:
                try:
                    existing_cache = (
                        db.query(DocCache)
                        .filter(DocCache.cache_key == cache_key)
                        .first()
                    )
                    if not existing_cache:
                        db.add(
                            DocCache(
                                cache_key=cache_key,
                                full_name=repo_info["full_name"],
                                commit_sha=commit_sha,
                                generation_version=GENERATION_VERSION,
                                readme=readme,
                                setup_guide=setup_guide,
                                architecture=architecture,
                                detected_stack=tech_stack,
                                file_count=file_count,
                            )
                        )
                        db.commit()
                except SQLAlchemyError as cache_save_err:
                    logger.warning("DocCache save failed (continuing): %s", cache_save_err)
                    try:
                        db.rollback()
                    except Exception:
                        pass

        dependencies_files = repo_context.get("dependencies_files") or []
        bash_script = script_generator.generate_bash_script(
            repo_name=repo_info["name"],
            languages=repo_info["languages"],
            frameworks=tech_stack.get("frameworks", []),
            dependencies_files=dependencies_files,
        )
        powershell_script = script_generator.generate_powershell_script(
            repo_name=repo_info["name"],
            languages=repo_info["languages"],
            frameworks=tech_stack.get("frameworks", []),
            dependencies_files=dependencies_files,
        )

        docker_compose = None
        if docker_detected:
            databases = tech_stack.get("databases", [])
            docker_compose = script_generator.generate_docker_compose(
                repo_name=repo_info["name"],
                languages=repo_info["languages"],
                frameworks=tech_stack.get("frameworks", []),
                has_database=len(databases) > 0,
                databases=databases,
            )

        # Persist scoped strictly to caller session
        db_start = time.perf_counter()
        try:
            now = datetime.now(timezone.utc)
            repo_db = (
                db.query(Repository)
                .filter(
                    Repository.session_id == session_id,
                    Repository.full_name == repo_info["full_name"],
                )
                .first()
            )
            stack_payload = {
                **tech_stack,
                "dependencies_files": dependencies_files,
                "has_docker": docker_detected,
            }
            if not repo_db:
                repo_db = Repository(
                    session_id=session_id,
                    name=repo_info["name"],
                    full_name=repo_info["full_name"],
                    github_url=repo_info["url"],
                    description=repo_info["description"],
                    primary_language=repo_info["primary_language"],
                    languages=repo_info["languages"],
                    detected_stack=stack_payload,
                    stars=repo_info["stars"],
                    forks=repo_info["forks"],
                    file_count=file_count,
                    last_analyzed=now,
                )
                db.add(repo_db)
                db.commit()
                db.refresh(repo_db)
            else:
                repo_db.description = repo_info["description"]
                repo_db.primary_language = repo_info["primary_language"]
                repo_db.languages = repo_info["languages"]
                repo_db.detected_stack = stack_payload
                repo_db.stars = repo_info["stars"]
                repo_db.forks = repo_info["forks"]
                repo_db.file_count = file_count
                repo_db.last_analyzed = now
                db.commit()

            documents = [
                ("readme", readme),
                ("setup", setup_guide),
                ("architecture", architecture),
            ]
            for doc_type, content in documents:
                db.query(Documentation).filter(
                    Documentation.repo_id == repo_db.id,
                    Documentation.doc_type == doc_type,
                ).delete()
                db.add(
                    Documentation(
                        repo_id=repo_db.id,
                        doc_type=doc_type,
                        content=content,
                    )
                )
            db.commit()
        except SQLAlchemyError as db_error:
            logger.warning("Database persistence failed (continuing): %s", db_error)
            try:
                db.rollback()
            except Exception:
                pass
        db_ms = round((time.perf_counter() - db_start) * 1000, 1)
        total_ms = round((time.perf_counter() - req_start) * 1000, 1)

        return CompleteOnboardingResponse(
            success=True,
            documentation={
                "readme": readme,
                "setup_guide": setup_guide,
                "architecture": architecture,
            },
            scripts={
                "bash": bash_script,
                "powershell": powershell_script,
                "docker_compose": docker_compose,
            },
            repository={
                "name": repo_info["name"],
                "full_name": repo_info["full_name"],
                "languages": repo_info["languages"],
                "frameworks": tech_stack.get("frameworks", []),
                "databases": tech_stack.get("databases", []),
                "tools": tech_stack.get("tools", []),
                "stars": repo_info["stars"],
                "file_count": file_count,
            },
            cached=cached,
            generation_time_seconds=round(total_ms / 1000.0, 2),
            timings={
                "github_ms": github_ms,
                "ai_ms": ai_ms,
                "db_ms": db_ms,
                "total_ms": total_ms,
            },
        )
    except HTTPException:
        raise
    except Exception as exc:
        _raise_for_upstream_error(exc)


@router.post(
    "/generate-scripts",
    response_model=ScriptResponse,
    dependencies=[Depends(rate_limit_analyze)],
)
def generate_setup_scripts(payload: GenerateDocsRequest):
    """Generate setup scripts only for a public GitHub repository."""
    try:
        analysis = github_service.analyze_repository_full(payload.repo_url)
        repo_info = analysis["repo_info"]
        tech_stack = analysis["tech_stack"]
        repo_context = analysis["repo_context"]
        docker_detected = has_docker_evidence(repo_context)
        dependencies_files = repo_context.get("dependencies_files") or []

        bash_script = script_generator.generate_bash_script(
            repo_name=repo_info["name"],
            languages=repo_info["languages"],
            frameworks=tech_stack.get("frameworks", []),
            dependencies_files=dependencies_files,
        )
        powershell_script = script_generator.generate_powershell_script(
            repo_name=repo_info["name"],
            languages=repo_info["languages"],
            frameworks=tech_stack.get("frameworks", []),
            dependencies_files=dependencies_files,
        )

        docker_compose = None
        if docker_detected:
            databases = tech_stack.get("databases", [])
            docker_compose = script_generator.generate_docker_compose(
                repo_name=repo_info["name"],
                languages=repo_info["languages"],
                frameworks=tech_stack.get("frameworks", []),
                has_database=len(databases) > 0,
                databases=databases,
            )

        return ScriptResponse(
            success=True,
            bash_script=bash_script,
            powershell_script=powershell_script,
            docker_compose=docker_compose,
        )
    except HTTPException:
        raise
    except Exception as exc:
        _raise_for_upstream_error(exc)


@router.get("/repo/{repo_full_name:path}")
def get_repository_docs(
    repo_full_name: str,
    request: Request,
    db: Session = Depends(get_db),
):
    """Retrieve saved documentation belonging strictly to the caller's session."""
    session_id = get_verified_session_id(request)
    if not session_id:
        raise HTTPException(status_code=404, detail="Repository not found")

    repo = (
        db.query(Repository)
        .filter(
            Repository.session_id == session_id,
            Repository.full_name == repo_full_name,
        )
        .first()
    )
    if not repo:
        raise HTTPException(status_code=404, detail="Repository not found")

    docs = (
        db.query(Documentation)
        .filter(Documentation.repo_id == repo.id)
        .all()
    )
    doc_map = {doc.doc_type: doc.content for doc in docs}
    detected = repo.detected_stack or {}
    languages = repo.languages or []
    frameworks = detected.get("frameworks", [])
    databases = detected.get("databases", [])
    tools = detected.get("tools", [])
    dependencies_files = detected.get("dependencies_files", [])
    has_docker = bool(detected.get("has_docker")) or ("Docker" in tools)

    bash_script = script_generator.generate_bash_script(
        repo_name=repo.name,
        languages=languages,
        frameworks=frameworks,
        dependencies_files=dependencies_files,
    )
    powershell_script = script_generator.generate_powershell_script(
        repo_name=repo.name,
        languages=languages,
        frameworks=frameworks,
        dependencies_files=dependencies_files,
    )
    docker_compose = (
        script_generator.generate_docker_compose(
            repo_name=repo.name,
            languages=languages,
            frameworks=frameworks,
            has_database=len(databases) > 0,
            databases=databases,
        )
        if has_docker
        else None
    )

    return {
        "success": True,
        "repository": {
            "name": repo.name,
            "full_name": repo.full_name,
            "languages": languages,
            "frameworks": frameworks,
            "databases": databases,
            "tools": tools,
            "stars": repo.stars or 0,
            "file_count": repo.file_count or 0,
        },
        "documentation": {
            "readme": doc_map.get("readme", ""),
            "setup_guide": doc_map.get("setup", ""),
            "architecture": doc_map.get("architecture", ""),
        },
        "scripts": {
            "bash": bash_script,
            "powershell": powershell_script,
            "docker_compose": docker_compose,
        },
    }

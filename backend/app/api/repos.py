from datetime import datetime, timezone
import logging
from typing import Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from ..config import get_settings
from ..database import get_db
from ..models.repository import Repository
from ..security import (
    get_or_create_session,
    get_verified_session_id,
    rate_limit_analyze,
)
from ..services.github_service import (
    GitHubRateLimitError,
    GitHubService,
    GitHubServiceError,
    InvalidRepoURLError,
    RepoNotFoundOrPrivateError,
)

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/repos",
    tags=["repositories"],
)

github_service = GitHubService()


class AnalyzeRepoRequest(BaseModel):
    repo_url: str = Field(..., min_length=1, max_length=300)


class RepoAnalysisResponse(BaseModel):
    success: bool
    repository: Optional[Dict] = None
    tech_stack: Optional[Dict] = None
    file_count: Optional[int] = None
    saved_to_db: bool = False
    error: Optional[str] = None


@router.post(
    "/analyze",
    response_model=RepoAnalysisResponse,
    dependencies=[Depends(rate_limit_analyze)],
)
def analyze_repository(
    payload: AnalyzeRepoRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
):
    """Analyze a public GitHub repository and store metadata for the caller's session."""
    try:
        session_id = get_or_create_session(request, response)
        analysis = github_service.analyze_repository_full(payload.repo_url)
        repo_info = analysis["repo_info"]
        tech_stack = analysis["tech_stack"]
        file_count = analysis["file_count"]
        repo_context = analysis["repo_context"]

        saved_to_db = False
        try:
            now = datetime.now(timezone.utc)
            existing_repo = (
                db.query(Repository)
                .filter(
                    Repository.session_id == session_id,
                    Repository.full_name == repo_info["full_name"],
                )
                .first()
            )
            stack_payload = {
                **tech_stack,
                "dependencies_files": repo_context.get("dependencies_files", []),
                "has_docker": bool(repo_context.get("has_docker")),
            }

            if existing_repo:
                existing_repo.description = repo_info["description"]
                existing_repo.primary_language = repo_info["primary_language"]
                existing_repo.languages = repo_info["languages"]
                existing_repo.detected_stack = stack_payload
                existing_repo.stars = repo_info["stars"]
                existing_repo.forks = repo_info["forks"]
                existing_repo.file_count = file_count
                existing_repo.last_analyzed = now
                db.commit()
            else:
                new_repo = Repository(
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
                db.add(new_repo)
                db.commit()
            saved_to_db = True
        except SQLAlchemyError as db_error:
            logger.warning("Failed to persist repository analysis: %s", db_error)
            try:
                db.rollback()
            except Exception:
                pass

        return RepoAnalysisResponse(
            success=True,
            repository=repo_info,
            tech_stack=tech_stack,
            file_count=file_count,
            saved_to_db=saved_to_db,
        )
    except InvalidRepoURLError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except RepoNotFoundOrPrivateError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except GitHubRateLimitError as exc:
        raise HTTPException(status_code=429, detail=str(exc))
    except GitHubServiceError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    except Exception:
        logger.exception("Unhandled error analyzing repository")
        raise HTTPException(status_code=500, detail="An unexpected server error occurred.")


@router.get("/list")
def list_repositories(
    request: Request,
    db: Session = Depends(get_db),
):
    """List repositories analyzed within the caller's own session."""
    session_id = get_verified_session_id(request)
    if not session_id:
        return {"count": 0, "repositories": []}

    repos = (
        db.query(Repository)
        .filter(Repository.session_id == session_id)
        .order_by(Repository.last_analyzed.desc())
        .all()
    )

    return {
        "count": len(repos),
        "repositories": [
            {
                "id": repo.id,
                "name": repo.name,
                "full_name": repo.full_name,
                "description": repo.description,
                "primary_language": repo.primary_language,
                "stars": repo.stars,
                "file_count": repo.file_count,
                "last_analyzed": (
                    repo.last_analyzed.isoformat()
                    if repo.last_analyzed
                    else None
                ),
            }
            for repo in repos
        ],
    }


@router.get("/test")
def test_github():
    """Debug-only GitHub connectivity check (disabled in production)."""
    if not get_settings().debug:
        raise HTTPException(status_code=404, detail="Not found")
    try:
        repo_info = github_service.get_repository("facebook/react")
        return {
            "status": "success",
            "message": "GitHub API connected successfully",
            "test_repo": repo_info["full_name"],
        }
    except Exception as exc:
        return {"status": "error", "message": str(exc)}

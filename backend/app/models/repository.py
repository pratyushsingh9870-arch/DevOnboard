import uuid
from sqlalchemy import Column, DateTime, Integer, JSON, String, UniqueConstraint
from sqlalchemy.sql import func

from ..database import Base


class Repository(Base):
    """Analyzed public GitHub repository scoped to a caller session."""

    __tablename__ = "repositories"
    __table_args__ = (
        UniqueConstraint("session_id", "full_name", name="uq_repo_session_full_name"),
    )

    id = Column(
        String,
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
    )

    session_id = Column(
        String,
        nullable=False,
        index=True,
        default="anonymous",
    )

    name = Column(String, nullable=False)

    full_name = Column(
        String,
        nullable=False,
        index=True,
    )

    github_url = Column(String, nullable=False)

    description = Column(String)

    # Tech stack
    primary_language = Column(String)
    languages = Column(JSON)
    detected_stack = Column(JSON)

    # Stats
    stars = Column(Integer, default=0)
    forks = Column(Integer, default=0)
    file_count = Column(Integer, default=0)

    # Metadata
    created_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
    )
    updated_at = Column(
        DateTime(timezone=True),
        onupdate=func.now(),
    )
    last_analyzed = Column(DateTime(timezone=True))

    def __repr__(self) -> str:
        return f"<Repository {self.full_name}>"

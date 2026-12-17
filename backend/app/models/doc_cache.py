from sqlalchemy import Column, DateTime, Integer, JSON, String, Text
from sqlalchemy.sql import func

from ..database import Base


class DocCache(Base):
    """
    Commit-SHA keyed cache for generated public repository documentation.

    Note: This cache stores only public repository outputs (never private
    repository data) and does not expose user session history. Each session
    still stores and queries its own `repositories` / `documentation` rows.
    """

    __tablename__ = "doc_cache"

    cache_key = Column(String, primary_key=True)
    full_name = Column(String, nullable=False, index=True)
    commit_sha = Column(String, nullable=False)
    generation_version = Column(String, nullable=False)

    readme = Column(Text, nullable=False)
    setup_guide = Column(Text, nullable=False)
    architecture = Column(Text, nullable=False)

    detected_stack = Column(JSON)
    file_count = Column(Integer, default=0)

    created_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
    )

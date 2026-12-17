from sqlalchemy import Column, DateTime, Integer, String
from sqlalchemy.sql import func

from ..database import Base


class RateLimitBucket(Base):
    """Persistent fixed-window rate limit counter for serverless deployments."""

    __tablename__ = "rate_limits"

    bucket_key = Column(String, primary_key=True)
    count = Column(Integer, nullable=False, default=0)
    expires_at = Column(DateTime(timezone=True), nullable=False, index=True)
    updated_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )

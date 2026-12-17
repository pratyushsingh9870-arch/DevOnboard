import logging
import threading

from sqlalchemy import create_engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import declarative_base, sessionmaker

from .config import get_settings

logger = logging.getLogger(__name__)
settings = get_settings()

_is_sqlite = "sqlite" in settings.database_url

_engine_kwargs = (
    {"connect_args": {"check_same_thread": False}}
    if _is_sqlite
    else {
        "pool_pre_ping": True,
        "pool_recycle": 300,
        "pool_size": 2,
        "max_overflow": 3,
    }
)

engine = create_engine(settings.database_url, **_engine_kwargs)

SessionLocal = sessionmaker(
    autocommit=False,
    autoflush=False,
    bind=engine,
)

Base = declarative_base()

_init_lock = threading.Lock()
_db_initialized = False


def init_db(force: bool = False) -> bool:
    """Create database tables idempotently without failing module imports."""
    global _db_initialized
    if _db_initialized and not force:
        return True

    with _init_lock:
        if _db_initialized and not force:
            return True
        try:
            # Ensure all models are registered before metadata creation
            from . import models  # noqa: F401

            Base.metadata.create_all(bind=engine)
            _db_initialized = True
            return True
        except SQLAlchemyError as exc:
            logger.warning("Database initialization deferred: %s", exc)
            return False


def get_db():
    """Yield a SQLAlchemy database session, ensuring tables exist first."""
    init_db()
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

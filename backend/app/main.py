from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .api import docs, repos
from .config import get_settings
from .database import init_db

settings = get_settings()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Initialize database tables at application startup without breaking imports."""
    init_db()
    yield


app = FastAPI(
    title=settings.app_name,
    description="AI-Powered Developer Onboarding Platform",
    version="1.0.0",
    lifespan=lifespan,
)

cors_origins = settings.parsed_cors_origins()
if cors_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Content-Type"],
    )

app.include_router(repos.router)
app.include_router(docs.router)


@app.get("/")
def root():
    return {"message": "Welcome to DevOnboard API", "version": "1.0.0"}


@app.get("/health")
def health():
    return {"status": "healthy"}

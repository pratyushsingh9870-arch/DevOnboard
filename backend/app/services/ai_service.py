import json
import logging
import re
import time
from typing import Dict, Optional

from openai import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    AuthenticationError,
    OpenAI,
    RateLimitError,
)

from ..config import get_settings

logger = logging.getLogger(__name__)


class AIConfigurationError(Exception):
    """Raised when OpenRouter credentials are missing or invalid."""


class AIRateLimitError(Exception):
    """Raised when OpenRouter rejects requests due to rate limits."""


class AITimeoutError(Exception):
    """Raised when OpenRouter fails to respond within the request timeout."""


class AIServiceError(Exception):
    """Raised when OpenRouter fails or returns invalid documentation."""


class AIService:
    """OpenRouter AI documentation generator with lazy init, timeouts, and validation."""

    def __init__(self, api_key: Optional[str] = None, model: Optional[str] = None):
        self._explicit_api_key = api_key
        self._explicit_model = model
        self._client: Optional[OpenAI] = None

    @property
    def model(self) -> str:
        return self._explicit_model or get_settings().openrouter_model

    @property
    def client(self) -> OpenAI:
        if self._client is None:
            api_key = (
                self._explicit_api_key
                if self._explicit_api_key is not None
                else get_settings().openrouter_api_key
            )
            api_key = (api_key or "").strip()
            if not api_key:
                raise AIConfigurationError(
                    "AI service is not configured. Please set OPENROUTER_API_KEY."
                )
            self._client = OpenAI(
                base_url="https://openrouter.ai/api/v1",
                api_key=api_key,
                timeout=90.0,
                max_retries=0,
                default_headers={
                    "X-Title": "DevOnboard",
                },
            )
        return self._client

    def _call_chat_completion(self, prompt: str, max_tokens: int = 4000) -> str:
        """Execute OpenRouter completion with bounded retry for transient errors."""
        attempts = 2
        last_error: Optional[Exception] = None

        for attempt in range(attempts):
            try:
                response = self.client.chat.completions.create(
                    model=self.model,
                    max_tokens=max_tokens,
                    messages=[{"role": "user", "content": prompt}],
                )
                content = (
                    response.choices[0].message.content
                    if response and response.choices
                    else None
                )
                if not content or not isinstance(content, str) or not content.strip():
                    raise AIServiceError("AI model returned an empty response.")
                return content
            except AIConfigurationError:
                raise
            except AuthenticationError as exc:
                raise AIConfigurationError(
                    "AI provider authentication failed. Check OPENROUTER_API_KEY."
                ) from exc
            except RateLimitError as exc:
                last_error = AIRateLimitError(
                    "AI provider is temporarily rate-limited. Please try again in a moment."
                )
                logger.warning("OpenRouter rate limit (attempt %d/%d): %s", attempt + 1, attempts, exc)
            except APITimeoutError as exc:
                last_error = AITimeoutError(
                    "AI documentation generation timed out. Please try again."
                )
                logger.warning("OpenRouter timeout (attempt %d/%d): %s", attempt + 1, attempts, exc)
            except APIConnectionError as exc:
                last_error = AIServiceError(
                    "Unable to reach AI provider. Please try again shortly."
                )
                logger.warning("OpenRouter connection error (attempt %d/%d): %s", attempt + 1, attempts, exc)
            except APIStatusError as exc:
                status = getattr(exc, "status_code", 500)
                if status == 429:
                    last_error = AIRateLimitError(
                        "AI provider is temporarily rate-limited. Please try again in a moment."
                    )
                elif status >= 500:
                    last_error = AIServiceError(
                        "AI provider experienced an upstream error. Please try again."
                    )
                else:
                    raise AIServiceError(
                        "AI provider rejected the generation request."
                    ) from exc
                logger.warning("OpenRouter status %s (attempt %d/%d)", status, attempt + 1, attempts)
            except AIServiceError as exc:
                last_error = exc
            except Exception as exc:
                logger.exception("Unexpected OpenRouter failure")
                raise AIServiceError(
                    "AI documentation generation failed unexpectedly."
                ) from exc

            if attempt + 1 < attempts:
                time.sleep(1.5)

        raise last_error or AIServiceError("AI documentation generation failed.")

    @staticmethod
    def _build_install_and_run_hints(repo_context: dict) -> tuple[str, str, str]:
        """Determine verified project type, install commands, and run command."""
        pkg_files: Dict[str, str] = repo_context.get("package_json_files") or {}
        req_files: Dict[str, str] = repo_context.get("requirements_files") or {}
        pyproject_files: Dict[str, str] = repo_context.get("pyproject_files") or {}
        all_files = [str(f).lower() for f in repo_context.get("all_files", [])]
        main_file_name = repo_context.get("main_file_name", "")

        has_node = bool(pkg_files) or bool(repo_context.get("package_json"))
        has_python = bool(req_files) or bool(pyproject_files) or bool(repo_context.get("requirements"))

        if has_node and has_python:
            project_type = "Full-Stack Monorepo (Python + JavaScript/Node.js)"
        elif has_node:
            project_type = "JavaScript/Node.js"
        elif has_python:
            project_type = "Python"
        elif any(f.endswith("go.mod") for f in all_files):
            project_type = "Go"
        elif any(f.endswith("cargo.toml") for f in all_files):
            project_type = "Rust"
        elif any(f.endswith("pom.xml") for f in all_files):
            project_type = "Java/Maven"
        elif any(f.endswith(("build.gradle", "build.gradle.kts")) for f in all_files):
            project_type = "Java/Gradle"
        elif any(f.endswith(".csproj") for f in all_files):
            project_type = "C#/.NET"
        else:
            project_type = "Unknown"

        install_commands = []
        run_commands = []

        # Python commands
        for path in req_files.keys() or (["requirements.txt"] if repo_context.get("requirements") else []):
            subdir = path.rsplit("/", 1)[0] if "/" in path else ""
            prefix = f"cd {subdir} && " if subdir else ""
            install_commands.append(f"{prefix}python -m venv venv && pip install -r {path.split('/')[-1]}")

        if not req_files and pyproject_files:
            for path in pyproject_files.keys():
                subdir = path.rsplit("/", 1)[0] if "/" in path else ""
                target = "." if not subdir else subdir
                install_commands.append(f"python -m venv venv && pip install -e {target}")

        combined_py = (
            "\n".join(req_files.values())
            + "\n"
            + "\n".join(pyproject_files.values())
            + "\n"
            + (repo_context.get("requirements") or "")
        ).lower()

        if has_python:
            if "fastapi" in combined_py:
                if main_file_name.endswith(".py"):
                    mod_path = main_file_name[:-3]
                    if mod_path.startswith("backend/"):
                        mod_path = mod_path[len("backend/"):]
                    run_commands.append(f"uvicorn {mod_path.replace('/', '.')}:app --reload")
                else:
                    run_commands.append("uvicorn app.main:app --reload")
            elif "flask" in combined_py:
                run_commands.append("flask run")
            elif "django" in combined_py and any(f.endswith("manage.py") for f in all_files):
                run_commands.append("python manage.py runserver")
            elif "streamlit" in combined_py:
                run_commands.append("streamlit run app.py")
            elif main_file_name.endswith(".py"):
                run_commands.append(f"python {main_file_name}")

        # Node commands
        pkg_items = list(pkg_files.items())
        if not pkg_items and repo_context.get("package_json"):
            pkg_items = [("package.json", repo_context["package_json"])]

        for path, raw_pkg in pkg_items:
            subdir = path.rsplit("/", 1)[0] if "/" in path else ""
            prefix = f"cd {subdir} && " if subdir else ""
            install_commands.append(f"{prefix}npm install")
            try:
                scripts = json.loads(raw_pkg).get("scripts", {})
            except Exception:
                scripts = {}
            if isinstance(scripts, dict):
                if "dev" in scripts:
                    run_commands.append(f"{prefix}npm run dev")
                elif "start" in scripts:
                    run_commands.append(f"{prefix}npm start")
                elif "serve" in scripts:
                    run_commands.append(f"{prefix}npm run serve")

        if not has_python and not has_node:
            if any(f.endswith("go.mod") for f in all_files):
                install_commands.append("go mod download")
                run_commands.append("go run .")
            elif any(f.endswith("cargo.toml") for f in all_files):
                install_commands.append("cargo build")
                run_commands.append("cargo run")
            elif any(f.endswith("pom.xml") for f in all_files):
                install_commands.append("./mvnw install")
                run_commands.append("./mvnw spring-boot:run")

        install_text = (
            "\n".join(install_commands)
            if install_commands
            else "# Follow the installation instructions provided by the repository."
        )
        run_text = (
            " | ".join(run_commands)
            if run_commands
            else "Refer to the repository README for the exact run command."
        )
        return project_type, install_text, run_text

    def generate_all_docs(self, repo_context: dict) -> dict:
        """Generate README, setup guide, and architecture docs using verified repo data."""
        name = repo_context.get("name", "Unknown")
        full_name = repo_context.get("full_name", name)
        description = repo_context.get("description", "No description available")
        stars = repo_context.get("stars", 0)
        forks = repo_context.get("forks", 0)
        watchers = repo_context.get("watchers", 0)
        license_name = repo_context.get("license", "Not specified")
        topics = repo_context.get("topics", [])
        created = repo_context.get("created_at", "")
        updated = repo_context.get("last_updated", "")
        primary_language = repo_context.get("primary_language", "")
        tech_stack = repo_context.get("tech_stack") or {}

        lang_percentages = repo_context.get("language_percentages", {})
        if lang_percentages:
            languages_text = ", ".join(
                f"{lang} ({pct}%)" for lang, pct in lang_percentages.items()
            )
        else:
            languages_text = ", ".join(repo_context.get("languages", []))

        project_type, installation_commands, run_command = self._build_install_and_run_hints(
            repo_context
        )

        context_parts = [
            f"Repository: {name} ({full_name})",
            f"URL: https://github.com/{full_name}",
            f"Description: {description}",
            f"Project Type: {project_type}",
            f"Primary Language: {primary_language}",
            f"Languages: {languages_text}",
            f"Frameworks: {', '.join(tech_stack.get('frameworks', [])) or 'None'}",
            f"Databases: {', '.join(tech_stack.get('databases', [])) or 'None'}",
            f"Tools: {', '.join(tech_stack.get('tools', [])) or 'None'}",
            f"Stars: {stars} | Forks: {forks} | Watchers: {watchers} | License: {license_name}",
            f"Created: {created} | Updated: {updated}",
            f"Topics: {', '.join(topics) if topics else 'None'}",
            f"Manifests: {', '.join(repo_context.get('dependencies_files', [])) or 'None'}",
            f"Detected Install Commands:\n{installation_commands}",
            f"Detected Run Command(s): {run_command}",
        ]

        existing_readme = repo_context.get("existing_readme") or ""
        if existing_readme:
            context_parts.append("\n--- EXISTING README ---\n" + existing_readme[:2200])

        req_files = repo_context.get("requirements_files") or {}
        if req_files:
            for path, text in req_files.items():
                context_parts.append(f"\n--- {path} ---\n{text[:1800]}")
        elif repo_context.get("requirements"):
            context_parts.append("\n--- REQUIREMENTS.TXT ---\n" + repo_context["requirements"][:1800])

        pyproject_files = repo_context.get("pyproject_files") or {}
        if pyproject_files:
            for path, text in pyproject_files.items():
                context_parts.append(f"\n--- {path} ---\n{text[:2000]}")

        pkg_files = repo_context.get("package_json_files") or {}
        if pkg_files:
            for path, text in pkg_files.items():
                context_parts.append(f"\n--- {path} ---\n{text[:2200]}")
        elif repo_context.get("package_json"):
            context_parts.append("\n--- PACKAGE.JSON ---\n" + repo_context["package_json"][:2200])

        main_file_name = repo_context.get("main_file_name") or ""
        main_file_content = repo_context.get("main_file_content") or ""
        if main_file_content:
            context_parts.append(
                f"\n--- MAIN FILE ({main_file_name}) ---\n{main_file_content[:1500]}"
            )

        all_files = repo_context.get("all_files") or []
        if all_files:
            context_parts.append(
                "\n--- KEY FILES ---\n"
                + "\n".join(str(file) for file in all_files[:50])
            )

        full_context = "\n".join(context_parts)

        prompt = f"""
You are a senior technical writer creating developer onboarding docs from verified GitHub repository data.
Use ONLY the repository evidence below. Never invent dependencies, files, commands, or features.

================ REPOSITORY DATA ================
{full_context}

================ RULES ================
1. Use the exact statistics, languages, and dependencies provided.
2. Installation and run commands must match the detected stack and directory structure (specify subdirectories like `backend/` or `frontend/` for monorepos).
3. Detected run command(s): {run_command}
4. Do NOT include any markdown badge images (`img.shields.io` or `![...](http...)`); verified repository badges are injected automatically.
5. Keep formatting crisp with clear headings, bullet lists, and fenced code blocks.

================ OUTPUT FORMAT ================
Return ALL three sections using these exact markers:

===README===
(Concise, professional README: overview, verified features, tech stack, installation, usage, project structure, contributing, license)

===SETUP===
(Practical step-by-step setup guide: prerequisites, installation, environment setup if evidenced, how to run, troubleshooting)

===ARCHITECTURE===
(Technical architecture overview: system overview, major components, directory layout, data flow)
"""

        raw_content = self._call_chat_completion(prompt, max_tokens=4500)
        normalized = raw_content.replace("\r\n", "\n").strip()

        pattern = re.compile(
            r"={2,}\s*(README|SETUP|ARCHITECTURE)\s*={2,}",
            re.IGNORECASE,
        )
        matches = list(pattern.finditer(normalized))

        readme = ""
        setup = ""
        architecture = ""

        for i, match in enumerate(matches):
            section_name = match.group(1).upper()
            start = match.end()
            end = matches[i + 1].start() if i + 1 < len(matches) else len(normalized)
            section_content = normalized[start:end].strip()

            if section_name == "README":
                readme = section_content
            elif section_name == "SETUP":
                setup = section_content
            elif section_name == "ARCHITECTURE":
                architecture = section_content

        if not readme and len(normalized) >= 120:
            readme = normalized

        if not readme or len(readme.strip()) < 40:
            raise AIServiceError(
                "AI failed to produce valid README documentation. Please try again."
            )

        if not setup:
            setup = (
                "## Setup Guide\n\n"
                f"### Installation\n\n```bash\n{installation_commands}\n```\n\n"
                f"### Running Locally\n\n```bash\n{run_command}\n```"
            )

        if not architecture:
            architecture = (
                "## Architecture Overview\n\n"
                f"**Project Type:** {project_type}\n\n"
                "### Key Files\n\n"
                + "\n".join(f"- `{f}`" for f in all_files[:20])
            )

        return {
            "readme": readme,
            "setup_guide": setup,
            "architecture": architecture,
        }

    def test_connection(self) -> bool:
        """Verify OpenRouter API connectivity."""
        content = self._call_chat_completion("Reply only with: API working", max_tokens=250)
        return "working" in content.lower()

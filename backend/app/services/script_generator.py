from typing import List, Optional


class ScriptGenerator:
    """
    Generate repository-aware setup scripts from verified repository evidence.

    Generated scripts are plain text artifacts for user review and are never
    executed automatically by the backend.
    """

    @staticmethod
    def _has_language(languages: List[str], language: str) -> bool:
        return any(str(item).lower() == language.lower() for item in languages)

    @staticmethod
    def _contains(values: List[str], value: str) -> bool:
        needle = value.lower()
        return any(needle in str(item).lower() for item in values)

    @staticmethod
    def _resolve_dependency_files(
        dependencies_files: Optional[List[str]],
        dependencies_file: Optional[str],
    ) -> List[str]:
        files: List[str] = []
        if dependencies_files:
            files.extend(str(f).strip() for f in dependencies_files if str(f).strip())
        if dependencies_file and dependencies_file.strip():
            files.append(dependencies_file.strip())
        return list(dict.fromkeys(files))

    @staticmethod
    def _split_dir_and_file(path: str) -> tuple[str, str]:
        cleaned = path.strip().lstrip("/")
        if "/" in cleaned:
            directory, filename = cleaned.rsplit("/", 1)
            return directory, filename
        return "", cleaned

    def generate_bash_script(
        self,
        repo_name: str,
        languages: List[str],
        frameworks: List[str],
        dependencies_file: Optional[str] = None,
        dependencies_files: Optional[List[str]] = None,
    ) -> str:
        """Generate a monorepo-aware Bash setup script."""
        languages = languages or []
        frameworks = frameworks or []
        dep_files = self._resolve_dependency_files(dependencies_files, dependencies_file)

        py_manifests = [
            f for f in dep_files
            if f.lower().endswith(("requirements.txt", "pyproject.toml"))
        ]
        node_manifests = [
            f for f in dep_files if f.lower().endswith("package.json")
        ]
        go_manifests = [f for f in dep_files if f.lower().endswith("go.mod")]
        rust_manifests = [f for f in dep_files if f.lower().endswith("cargo.toml")]

        has_python = bool(py_manifests) or (
            self._has_language(languages, "Python")
            or self._contains(frameworks, "django")
            or self._contains(frameworks, "flask")
            or self._contains(frameworks, "fastapi")
        )
        has_node = bool(node_manifests) or (
            self._has_language(languages, "JavaScript")
            or self._has_language(languages, "TypeScript")
            or self._contains(frameworks, "react")
            or self._contains(frameworks, "next")
            or self._contains(frameworks, "vue")
            or self._contains(frameworks, "angular")
            or self._contains(frameworks, "express")
        )

        lines = [
            "#!/usr/bin/env bash",
            "set -euo pipefail",
            "",
            "echo 'DevOnboard Setup Script'",
            f"echo 'Setting up {repo_name}...'",
            "echo ''",
            "",
        ]

        if has_python:
            lines.extend([
                "# Python Setup",
                "echo 'Python project detected'",
                "if ! command -v python3 >/dev/null 2>&1; then",
                "    echo 'Python 3 is required but was not found.'",
                "    exit 1",
                "fi",
                "",
            ])
            targets = py_manifests or [""]
            for manifest in targets:
                subdir, filename = self._split_dir_and_file(manifest)
                venv_dir = f"{subdir}/venv" if subdir else "venv"
                lines.extend([
                    f"python3 -m venv \"{venv_dir}\"",
                    f"source \"{venv_dir}/bin/activate\"",
                ])
                if filename.lower() == "requirements.txt":
                    lines.extend([
                        f"if [ -f \"{manifest}\" ]; then",
                        f"    echo 'Installing Python dependencies from {manifest}...'",
                        f"    python -m pip install -r \"{manifest}\"",
                        "fi",
                    ])
                elif filename.lower() == "pyproject.toml":
                    target_dir = subdir or "."
                    lines.extend([
                        f"if [ -f \"{manifest}\" ]; then",
                        f"    echo 'Installing Python package from {manifest}...'",
                        f"    python -m pip install -e \"{target_dir}\"",
                        "fi",
                    ])
                lines.extend(["deactivate || true", ""])

        if has_node:
            lines.extend([
                "# Node.js Setup",
                "echo 'JavaScript/Node.js project detected'",
                "if ! command -v node >/dev/null 2>&1; then",
                "    echo 'Node.js is required but was not found.'",
                "    exit 1",
                "fi",
                "if ! command -v npm >/dev/null 2>&1; then",
                "    echo 'npm is required but was not found.'",
                "    exit 1",
                "fi",
                "",
            ])
            targets = node_manifests or ["package.json"]
            for manifest in targets:
                subdir, _ = self._split_dir_and_file(manifest)
                install_cmd = f"npm --prefix \"{subdir}\" install" if subdir else "npm install"
                lines.extend([
                    f"if [ -f \"{manifest}\" ]; then",
                    f"    echo 'Installing Node.js dependencies from {manifest}...'",
                    f"    {install_cmd}",
                    "else",
                    f"    echo '{manifest} was not found.'",
                    "fi",
                    "",
                ])

        if go_manifests:
            lines.extend([
                "# Go Setup",
                "if command -v go >/dev/null 2>&1; then",
                "    echo 'Downloading Go modules...'",
                "    go mod download",
                "fi",
                "",
            ])

        if rust_manifests:
            lines.extend([
                "# Rust Setup",
                "if command -v cargo >/dev/null 2>&1; then",
                "    echo 'Fetching Rust dependencies...'",
                "    cargo fetch",
                "fi",
                "",
            ])

        if not has_python and not has_node and not go_manifests and not rust_manifests:
            lines.extend([
                "echo 'No supported dependency manifest was detected.'",
                "echo 'Please follow the repository README for setup instructions.'",
                "",
            ])

        lines.extend([
            "echo ''",
            "echo 'Setup preparation complete!'",
            f"echo 'Repository: {repo_name}'",
            "echo 'Next steps: review README.md and SETUP.md before running.'",
            "",
        ])
        return "\n".join(lines)

    def generate_powershell_script(
        self,
        repo_name: str,
        languages: List[str],
        frameworks: List[str],
        dependencies_file: Optional[str] = None,
        dependencies_files: Optional[List[str]] = None,
    ) -> str:
        """Generate a monorepo-aware PowerShell setup script for Windows."""
        languages = languages or []
        frameworks = frameworks or []
        dep_files = self._resolve_dependency_files(dependencies_files, dependencies_file)

        py_manifests = [
            f for f in dep_files
            if f.lower().endswith(("requirements.txt", "pyproject.toml"))
        ]
        node_manifests = [
            f for f in dep_files if f.lower().endswith("package.json")
        ]

        has_python = bool(py_manifests) or (
            self._has_language(languages, "Python")
            or self._contains(frameworks, "django")
            or self._contains(frameworks, "flask")
            or self._contains(frameworks, "fastapi")
        )
        has_node = bool(node_manifests) or (
            self._has_language(languages, "JavaScript")
            or self._has_language(languages, "TypeScript")
            or self._contains(frameworks, "react")
            or self._contains(frameworks, "next")
            or self._contains(frameworks, "vue")
            or self._contains(frameworks, "angular")
            or self._contains(frameworks, "express")
        )

        lines = [
            "# DevOnboard Setup Script for Windows",
            "$ErrorActionPreference = 'Stop'",
            "",
            "Write-Host 'DevOnboard Setup Script' -ForegroundColor Green",
            f"Write-Host 'Setting up {repo_name}...'",
            "Write-Host ''",
            "",
        ]

        if has_python:
            lines.extend([
                "# Python Setup",
                "Write-Host 'Python project detected' -ForegroundColor Cyan",
                "$pythonInstalled = Get-Command python -ErrorAction SilentlyContinue",
                "if (-not $pythonInstalled) {",
                "    Write-Host 'Python 3 is required but was not found.' -ForegroundColor Red",
                "    exit 1",
                "}",
                "",
            ])
            targets = py_manifests or [""]
            for manifest in targets:
                subdir, filename = self._split_dir_and_file(manifest)
                win_manifest = manifest.replace("/", "\\")
                venv_dir = f"{subdir}\\venv" if subdir else "venv"
                lines.extend([
                    f"python -m venv \"{venv_dir}\"",
                    f"& \".\\{venv_dir}\\Scripts\\Activate.ps1\"",
                ])
                if filename.lower() == "requirements.txt":
                    lines.extend([
                        f"if (Test-Path \"{win_manifest}\") {{",
                        f"    Write-Host 'Installing Python dependencies from {manifest}...'",
                        f"    python -m pip install -r \"{win_manifest}\"",
                        "}",
                    ])
                elif filename.lower() == "pyproject.toml":
                    target_dir = subdir or "."
                    lines.extend([
                        f"if (Test-Path \"{win_manifest}\") {{",
                        f"    Write-Host 'Installing Python package from {manifest}...'",
                        f"    python -m pip install -e \"{target_dir}\"",
                        "}",
                    ])
                lines.extend(["if (Get-Command deactivate -ErrorAction SilentlyContinue) { deactivate }", ""])

        if has_node:
            lines.extend([
                "# Node.js Setup",
                "Write-Host 'JavaScript/Node.js project detected' -ForegroundColor Cyan",
                "$nodeInstalled = Get-Command node -ErrorAction SilentlyContinue",
                "if (-not $nodeInstalled) {",
                "    Write-Host 'Node.js is required but was not found.' -ForegroundColor Red",
                "    exit 1",
                "}",
                "$npmInstalled = Get-Command npm -ErrorAction SilentlyContinue",
                "if (-not $npmInstalled) {",
                "    Write-Host 'npm is required but was not found.' -ForegroundColor Red",
                "    exit 1",
                "}",
                "",
            ])
            targets = node_manifests or ["package.json"]
            for manifest in targets:
                subdir, _ = self._split_dir_and_file(manifest)
                win_manifest = manifest.replace("/", "\\")
                lines.append(f"if (Test-Path \"{win_manifest}\") {{")
                lines.append(f"    Write-Host 'Installing Node.js dependencies from {manifest}...'")
                if subdir:
                    lines.extend([
                        f"    Push-Location \"{subdir}\"",
                        "    try { npm install } finally { Pop-Location }",
                    ])
                else:
                    lines.append("    npm install")
                lines.extend(["}", ""])

        if not has_python and not has_node:
            lines.extend([
                "Write-Host 'No supported dependency manifest was detected.'",
                "Write-Host 'Please follow the repository README for setup instructions.'",
                "",
            ])

        lines.extend([
            "Write-Host ''",
            "Write-Host 'Setup preparation complete!' -ForegroundColor Green",
            f"Write-Host 'Repository: {repo_name}'",
            "Write-Host 'Next steps: review README.md and SETUP.md before running.' -ForegroundColor Yellow",
            "",
        ])
        return "\n".join(lines)

    def generate_docker_compose(
        self,
        repo_name: str,
        languages: List[str],
        frameworks: List[str],
        has_database: bool = False,
        databases: Optional[List[str]] = None,
    ) -> str:
        """Generate valid YAML Docker Compose configuration without duplicate service keys."""
        languages = languages or []
        frameworks = frameworks or []
        databases = databases or []

        has_node = (
            self._has_language(languages, "JavaScript")
            or self._has_language(languages, "TypeScript")
            or self._contains(frameworks, "react")
            or self._contains(frameworks, "next")
            or self._contains(frameworks, "vue")
            or self._contains(frameworks, "express")
        )
        has_python = (
            self._has_language(languages, "Python")
            or self._contains(frameworks, "fastapi")
            or self._contains(frameworks, "django")
            or self._contains(frameworks, "flask")
        )

        compose_lines = ["services:"]

        if has_node and has_python:
            compose_lines.extend([
                "  backend:",
                "    build:",
                "      context: .",
                "      dockerfile: Dockerfile",
                "    ports:",
                "      - \"8000:8000\"",
                "    volumes:",
                "      - .:/app",
                "",
                "  frontend:",
                "    build:",
                "      context: .",
                "      dockerfile: Dockerfile",
                "    ports:",
                "      - \"3000:3000\"",
                "    volumes:",
                "      - .:/app",
                "      - /app/node_modules",
                "",
            ])
        elif has_node:
            compose_lines.extend([
                "  app:",
                "    build:",
                "      context: .",
                "      dockerfile: Dockerfile",
                "    ports:",
                "      - \"3000:3000\"",
                "    volumes:",
                "      - .:/app",
                "      - /app/node_modules",
                "",
            ])
        elif has_python:
            compose_lines.extend([
                "  app:",
                "    build:",
                "      context: .",
                "      dockerfile: Dockerfile",
                "    ports:",
                "      - \"8000:8000\"",
                "    volumes:",
                "      - .:/app",
                "",
            ])
        else:
            compose_lines.extend([
                "  app:",
                "    build:",
                "      context: .",
                "      dockerfile: Dockerfile",
                "    ports:",
                "      - \"8080:8080\"",
                "",
            ])

        if has_database or databases:
            db_lower = [d.lower() for d in databases]
            if "mysql" in db_lower:
                compose_lines.extend([
                    "  db:",
                    "    image: mysql:8",
                    "    environment:",
                    "      MYSQL_DATABASE: app",
                    "      MYSQL_ROOT_PASSWORD: changeme",
                    "    ports:",
                    "      - \"3306:3306\"",
                    "",
                ])
            elif "mongodb" in db_lower:
                compose_lines.extend([
                    "  db:",
                    "    image: mongo:7",
                    "    ports:",
                    "      - \"27017:27017\"",
                    "",
                ])
            elif "redis" in db_lower and "postgresql" not in db_lower:
                compose_lines.extend([
                    "  redis:",
                    "    image: redis:7-alpine",
                    "    ports:",
                    "      - \"6379:6379\"",
                    "",
                ])
            else:
                compose_lines.extend([
                    "  db:",
                    "    image: postgres:16-alpine",
                    "    environment:",
                    "      POSTGRES_DB: app",
                    "      POSTGRES_USER: postgres",
                    "      POSTGRES_PASSWORD: changeme",
                    "    ports:",
                    "      - \"5432:5432\"",
                    "",
                ])

        return "\n".join(compose_lines)

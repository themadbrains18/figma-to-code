"""
project_scanner.py — Scan PROJECT_DIR to understand existing codebase

Gives Claude full awareness of what already exists:
  - Which section components are built
  - Which data files exist
  - Which UI components are available
  - Which shared utilities/hooks/types exist

This context is injected into every prompt so Claude makes
smart reuse decisions instead of rebuilding from scratch.
"""

import logging
from pathlib import Path

log = logging.getLogger(__name__)


class ProjectScanner:
    def __init__(self, project_dir: str):
        self.root = Path(project_dir).resolve()
        self._cache: dict | None = None

    def scan(self) -> dict:
        """
        Scan project and return structured context.
        Cached after first call (project doesn't change mid-pipeline).
        """
        if self._cache:
            return self._cache

        self._cache = {
            "sections": self._scan_dir("src/components/sections", "*.tsx"),
            "ui": self._scan_dir("src/components/ui", "*.tsx"),
            "layout": self._scan_dir("src/components/layout", "*.tsx"),
            "data": self._scan_dir("src/data", "*.ts"),
            "hooks": self._scan_dir("src/hooks", "*.ts"),
            "types": self._scan_dir("src/types", "*.ts"),
            "lib": self._scan_dir("src/lib", "*.ts"),
            "pages": self._scan_pages(),
        }

        total = sum(len(v) for v in self._cache.values())
        log.info(f"  Project scan: {total} existing file(s) found.")
        return self._cache

    def get_context_block(self) -> str:
        """
        Compact context block — just file names, no verbose descriptions.
        .claude/rules/ already tells Claude HOW to use these; we just list WHAT exists.
        """
        ctx = self.scan()

        categories = [
            ("Sections", "sections/", ctx["sections"]),
            ("UI", "ui/", ctx["ui"]),
            ("Layout", "layout/", ctx["layout"]),
            ("Data", "data/", ctx["data"]),
            ("Hooks", "hooks/", ctx["hooks"]),
            ("Types", "types/", ctx["types"]),
            ("Lib", "lib/", ctx["lib"]),
        ]

        parts = []
        for label, _prefix, files in categories:
            if files:
                names = ", ".join(f.replace(".tsx", "").replace(".ts", "") for f in files)
                parts.append(f"**{label}:** {names}")

        if not parts:
            return ""

        return "## Existing Files (reuse, don't rebuild)\n" + "\n".join(parts)

    def get_existing_section_names(self) -> list[str]:
        """Return list of existing section component file names (without extension)."""
        return [f.replace(".tsx", "") for f in self.scan()["sections"]]

    # ── Internal ──────────────────────────────────────────────────────────────

    def _scan_dir(self, rel_path: str, pattern: str) -> list[str]:
        """List files in a directory, return just filenames."""
        directory = self.root / rel_path
        if not directory.exists():
            return []
        return sorted(f.name for f in directory.glob(pattern) if f.is_file())

    def _scan_pages(self) -> list[str]:
        """Find all page.tsx files under src/app/."""
        app_dir = self.root / "src" / "app"
        if not app_dir.exists():
            return []
        pages = []
        for p in app_dir.rglob("page.tsx"):
            rel = str(p.relative_to(app_dir))
            pages.append(rel)
        return sorted(pages)

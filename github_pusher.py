"""
github_pusher.py — Git add, commit, and push generated files
"""

import subprocess
import logging
from pathlib import Path

log = logging.getLogger(__name__)


class GitHubPusher:
    def __init__(self, project_dir: str, branch: str = "main"):
        self.project_dir = Path(project_dir).resolve()
        self.branch = branch

    def push(self, files: list[str], commit_message: str) -> bool:
        """
        Stage given files, commit, and push to remote.
        Returns True on success.
        """
        if not files:
            log.warning("No files to push.")
            return False

        try:
            # Stage specific files
            self._run(["git", "add", "--"] + files)

            # Check if there's anything staged
            status = self._run(["git", "diff", "--cached", "--name-only"], capture=True)
            if not status.strip():
                log.info("  Nothing staged — skipping commit.")
                return True

            # Commit
            self._run(["git", "commit", "-m", commit_message])

            # Push
            self._run(["git", "push", "origin", self.branch])
            log.info(f"  Pushed: {commit_message}")
            return True

        except subprocess.CalledProcessError as e:
            log.error(f"Git error: {e.stderr}")
            raise

    # ── Internal ─────────────────────────────────────────────────────────────

    def _run(self, cmd: list[str], capture: bool = False) -> str:
        result = subprocess.run(
            cmd,
            cwd=str(self.project_dir),
            check=True,
            capture_output=True,
            text=True,
        )
        if not capture:
            if result.stdout:
                log.debug(f"  git: {result.stdout.strip()}")
        return result.stdout

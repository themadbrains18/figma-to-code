"""
claude_runner.py — Async Claude Code CLI runner

Uses the locally installed `claude` CLI (Claude Code).
Runs in the PROJECT_DIR so .claude/rules/ are automatically loaded by the CLI.
Supports extended thinking via --model flag.

Each section gets its own async subprocess via asyncio.create_subprocess_exec.
All sections of a screen run concurrently; semaphore caps parallelism.
"""

import asyncio
import logging
import os
import re
from pathlib import Path

log = logging.getLogger(__name__)

# Max concurrent claude CLI processes at one time
CONCURRENCY_LIMIT = 5

# Timeout per section (seconds)
SECTION_TIMEOUT = 900  # 15 min — opus needs more time for pixel-perfect output


class ClaudeRunner:
    def __init__(self, project_dir: str, model: str | None = None):
        self.project_dir = Path(project_dir).resolve()
        if not self.project_dir.exists():
            raise FileNotFoundError(f"Project dir not found: {self.project_dir}")
        self._semaphore = asyncio.Semaphore(CONCURRENCY_LIMIT)
        self.model = model

    # ── Public API ───────────────────────────────────────────────────────────

    async def run(self, prompt_data: dict) -> dict:
        """
        Run Claude Code CLI for one section.
        Returns {"success": bool, "files": [...], "error": str|None}
        """
        section_name = prompt_data["section_name"]
        output_path = prompt_data["output_path"]
        prompt_text = prompt_data["prompt"]

        try:
            async with self._semaphore:
                log.info(f"    ▶ Starting : {section_name}")
                result = await self._run_cli(prompt_text, output_path)
                status = "✅" if result["success"] else "❌"
                log.info(f"    {status} Finished: {section_name}")
                return result
        except Exception as e:
            return {"success": False, "files": [], "error": str(e)}

    # ── CLI runner ───────────────────────────────────────────────────────────

    async def _run_cli(self, prompt_text: str, output_path: str) -> dict:
        """
        Launch `claude` CLI as a non-blocking async subprocess.

        The CLI runs with cwd=PROJECT_DIR so it automatically picks up
        .claude/rules/ and .claude/settings.json from the project.

        Flags:
          --print                        non-interactive / pipe mode
          --dangerously-skip-permissions  auto-approve all file writes
          --allowedTools                  Edit,Write,Bash(git:false)
          --model                        model to use (supports thinking)
        """
        full_prompt = (
            f"Create the file at {output_path} based on this spec:\n\n"
            f"{prompt_text}"
        )

        cmd = [
            "claude",
            "--print",
            "--dangerously-skip-permissions",
            "--allowedTools", "Edit,Write,Bash(git:false)",
        ]

        # Add model flag if specified
        if self.model:
            cmd.extend(["--model", self.model])

        # Strip CLAUDECODE env var to allow running from inside Claude Code
        env = {k: v for k, v in os.environ.items() if k != "CLAUDECODE"}

        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=str(self.project_dir),
            env=env,
        )

        try:
            stdout, stderr = await asyncio.wait_for(
                proc.communicate(input=full_prompt.encode()),
                timeout=SECTION_TIMEOUT,
            )
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            return {
                "success": False,
                "files": [],
                "error": f"Timed out after {SECTION_TIMEOUT}s",
            }

        if proc.returncode != 0:
            err_msg = (
                stderr.decode().strip()
                or stdout.decode().strip()
                or f"Exit code {proc.returncode}"
            )
            return {"success": False, "files": [], "error": err_msg}

        # Check if the primary output file was created
        full_output_path = self.project_dir / output_path
        files = [output_path] if full_output_path.exists() else []

        # Also check for data file that might have been created
        # e.g., src/data/hero-section.ts alongside src/components/sections/HeroSection.tsx
        if "sections/" in output_path:
            component_file = Path(output_path).stem  # e.g., "HeroSection"
            # Convert PascalCase to kebab-case for data file
            slug = re.sub(r"(?<!^)(?=[A-Z])", "-", component_file).lower()
            data_path = f"src/data/{slug}.ts"
            if (self.project_dir / data_path).exists() and data_path not in files:
                files.append(data_path)

        return {"success": True, "files": files, "error": None}

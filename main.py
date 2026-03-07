#!/usr/bin/env python3
"""
Figma → Code Automation Pipeline
Flow: Airtable → Figma API → Prompt Builder → Claude Code CLI → GitHub Push

Phase 1: Page Expansion
  - Fetch pending Page rows from Airtable
  - For each Page, call Figma API to extract child sections
  - Create Section rows in Airtable with correct Figma URLs

Phase 2: Section Processing
  - Each Airtable row = ONE section to build
  - Desktop URL points to the specific Figma section node
  - Component Name tells us the output file
  - Section Type: "New" (create) or "Existing" (update)
  - Page Slug groups sections into page.tsx files

All sections run concurrently. Pages are generated after all sections complete.
"""

import asyncio
import logging
from pathlib import Path
from collections import defaultdict
from airtable_client import AirtableClient
from figma_client import FigmaClient
from prompt_builder import PromptBuilder
from claude_runner import ClaudeRunner
from github_pusher import GitHubPusher
from project_scanner import ProjectScanner
from section_cache import SectionCache
from config import load_config

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[logging.StreamHandler(), logging.FileHandler("pipeline.log")],
)
log = logging.getLogger(__name__)


# ══════════════════════════════════════════════════════════════════════════════
# Phase 1: Page Expansion — Figma page → Airtable section rows
# ══════════════════════════════════════════════════════════════════════════════

async def expand_page(
    page: dict,
    figma: FigmaClient,
    airtable: AirtableClient,
    cache: SectionCache,
) -> None:
    """
    Expand a Page row into individual Section rows.
    Fetches Figma page → extracts child sections → creates Airtable rows.

    Detection: compares actual Figma structure (children types, count, dimensions)
      against cached fingerprints. Same name ≠ same component.
      Different shape = NEW. Same shape, different colors = REUSE.
    """
    page_name = page["name"]
    record_id = page["id"]

    log.info(f"\n{'='*60}")
    log.info(f"Page     : {page_name}")
    log.info(f"Desktop  : {page['desktop_url']}")
    log.info(f"Mobile   : {page.get('mobile_url') or 'Not provided'}")
    log.info(f"Page Slug: {page.get('page_slug') or '/'}")

    airtable.update_status(record_id, "processing")

    try:
        # ── Fetch Figma page and extract sections ─────────────────────────
        desktop_sections = await asyncio.to_thread(
            figma.get_sections_from_page, page["desktop_url"]
        )

        if not desktop_sections:
            log.warning(f"  No sections found in '{page_name}'. Marking as done.")
            airtable.update_status(record_id, "done")
            return

        # ── If mobile URL provided, extract mobile sections too ───────────
        mobile_sections = []
        if page.get("mobile_url"):
            mobile_sections = await asyncio.to_thread(
                figma.get_sections_from_page, page["mobile_url"]
            )

        # Build a name → URL lookup for mobile sections
        mobile_url_map = {}
        for ms in mobile_sections:
            mobile_url_map[ms["name"]] = ms["figma_url"]

        # ── Auto-detect reusable sections (STRUCTURE only, not names) ─────
        # A section is "Existing" ONLY if its Figma structure (children types,
        # count, dimensions) matches an already-built component.
        # Same name ≠ same component. Different shape = NEW, even if name matches.
        log.info(f"\n  🔍 Detecting reusable sections by structure (not name)...\n")

        rows_to_create = []
        new_count = 0
        reuse_count = 0

        log.info(f"  {'#':>3s}  {'Status':<16s}  {'Figma Section Name':<40s}  {'Component Name':<40s}  {'File Path'}")
        log.info(f"  {'─'*3}  {'─'*16}  {'─'*40}  {'─'*40}  {'─'*50}")

        for i, s in enumerate(desktop_sections, 1):
            component = s["component_name"]
            section_type = "New"
            status_tag = "🆕 NEW"
            change_instruction = ""

            # Structure-based match against cache (previously built sections)
            matched_name, similarity = cache.find_similar_section(s)
            if matched_name:
                # If cached name is generic (Frame1234), use new human-readable name
                if cache.is_generic_name(matched_name):
                    new_readable = s["component_name"]
                    log.info(f"       📝 Renaming cache: {matched_name} → {new_readable}")
                    cache.rename_entry(matched_name, new_readable)
                    component = new_readable
                else:
                    component = matched_name

                section_type = "Existing"
                status_tag = f"♻️ REUSE {int(similarity*100)}%"
                reuse_count += 1

                # Detect what changed (colors, images, text)
                diff = cache.detect_changes(component, s)
                change_instruction = diff["instruction"]

            if section_type == "New":
                new_count += 1

            file_path = f"src/components/sections/{component}.tsx"
            mobile_match = " 📱" if s["name"] in mobile_url_map else ""

            log.info(
                f"  {i:3d}  {status_tag:<16s}  {s['name']:<40s}  {component:<40s}  {file_path}{mobile_match}"
            )
            log.info(f"       Desktop: {s['figma_url']}")
            if s["name"] in mobile_url_map:
                log.info(f"       Mobile : {mobile_url_map[s['name']]}")

            # Print detected changes + Claude prompt for REUSE sections
            if change_instruction:
                log.info(f"       ┌─── Claude Prompt ───────────────────────────────")
                for line in change_instruction.split("\n"):
                    log.info(f"       │ {line}")
                log.info(f"       └────────────────────────────────────────────────")

            row = {
                "name": s["name"],
                "desktop_url": s["figma_url"],
                "component_name": component,
                "section_type": section_type,
                "page_slug": page.get("page_slug", ""),
                "sort_order": i,  # preserve Figma Y-position order (top → bottom)
            }
            if change_instruction:
                row["section_prompt"] = change_instruction
            if s["name"] in mobile_url_map:
                row["mobile_url"] = mobile_url_map[s["name"]]
            rows_to_create.append(row)

        log.info(f"\n  Summary: {new_count} new, {reuse_count} reusable")

        created_ids = airtable.create_section_rows(rows_to_create)
        log.info(f"  ✅ Created {len(created_ids)} Section rows in Airtable for '{page_name}'")

        airtable.update_status(record_id, "done")

    except Exception as e:
        log.error(f"  ❌ Failed to expand '{page_name}': {e}", exc_info=True)
        log.info("  💡 To retry: set Status to 'retry' in Airtable and re-run the pipeline.")
        airtable.update_status(record_id, "failed")


# ══════════════════════════════════════════════════════════════════════════════
# Phase 2: Section Processing — Claude Code CLI (currently commented out)
# ══════════════════════════════════════════════════════════════════════════════

async def process_section(
    section: dict,
    figma: FigmaClient,
    builder: PromptBuilder,
    claude: ClaudeRunner,
    project_context: str,
) -> dict:
    """
    Process one Airtable row = one section.
    Returns: {"success": bool, "section": dict, "files": list, "error": str|None}
    """
    component = section["component_name"]
    record_id = section["id"]

    try:
        # ── Fetch Figma node (desktop + mobile in parallel) ───────────────
        desktop_task = asyncio.to_thread(figma.get_node, section["desktop_url"])
        mobile_task = (
            asyncio.to_thread(figma.get_node, section["mobile_url"])
            if section.get("mobile_url")
            else asyncio.sleep(0, result=None)
        )

        desktop_node, mobile_node = await asyncio.gather(desktop_task, mobile_task)

        # ── Build prompt ──────────────────────────────────────────────────
        prompt_data = builder.build_section_prompt(
            section=section,
            desktop_node=desktop_node,
            mobile_node=mobile_node,
            project_context=project_context,
        )

        # ── Run Claude ────────────────────────────────────────────────────
        result = await claude.run(prompt_data)

        if isinstance(result, Exception):
            return {"success": False, "section": section, "files": [], "error": str(result)}

        if result["success"]:
            return {"success": True, "section": section, "files": result.get("files", []), "error": None}
        else:
            return {"success": False, "section": section, "files": [], "error": result["error"]}

    except Exception as e:
        return {"success": False, "section": section, "files": [], "error": str(e)}


# ══════════════════════════════════════════════════════════════════════════════
# Pipeline
# ══════════════════════════════════════════════════════════════════════════════

async def run_pipeline() -> None:
    config = load_config()
    project_dir = Path(config["PROJECT_DIR"]).resolve()

    airtable = AirtableClient(
        token=config["AIRTABLE_TOKEN"],
        base_id=config["AIRTABLE_BASE_ID"],
        table_name=config["AIRTABLE_TABLE_NAME"],
    )
    figma = FigmaClient(config["FIGMA_TOKEN"])
    builder = PromptBuilder(config["PROJECT_DIR"], brand_name=config.get("BRAND_NAME", ""))
    cache = SectionCache()
    # claude = ClaudeRunner(
    #     project_dir=config["PROJECT_DIR"],
    #     model=config.get("CLAUDE_MODEL"),
    # )
    # github = GitHubPusher(config["PROJECT_DIR"], config["GITHUB_BRANCH"])

    # ── Phase 1: Page Expansion ───────────────────────────────────────────
    log.info("Fetching pending pages from Airtable...")
    pages = airtable.get_pending_pages()

    if pages:
        log.info(f"Found {len(pages)} page(s) to expand.\n")
        for page in pages:
            await expand_page(page, figma, airtable, cache)
    else:
        log.info("No pending pages found.")

    # ── Phase 2: Section Processing (Claude CLI) ────────────────────────────
    log.info("\nFetching pending sections from Airtable...")
    sections = airtable.get_pending_sections()

    if sections:
        log.info(f"Found {len(sections)} section(s) ready for processing.\n")

        for idx, s in enumerate(sections, 1):
            section_type = s.get("section_type", "New")
            order = s.get("sort_order", "?")
            log.info(f"  #{order:<3} [{section_type:8s}] {s['component_name']:30s} → {s.get('page_slug') or '/'}")
            log.info(f"            Desktop: {s['desktop_url']}")
            if s.get("mobile_url"):
                log.info(f"            Mobile : {s['mobile_url']}")

        claude_enabled = config.get("CLAUDE_ENABLED", "false").lower() == "true"

        if not claude_enabled:
            log.info("\n  ⏸️  Claude CLI processing is DISABLED. Set CLAUDE_ENABLED=true in .env to enable.")
        else:
            log.info("\n  🚀 Claude CLI processing is ENABLED. Starting...\n")

            claude = ClaudeRunner(project_dir=config["PROJECT_DIR"], model=config.get("CLAUDE_MODEL"))
            github = GitHubPusher(config["PROJECT_DIR"], config["GITHUB_BRANCH"])
            scanner = ProjectScanner(config["PROJECT_DIR"])

            # Mark all as processing
            for s in sections:
                airtable.update_status(s["id"], "processing")

            # Scan project context
            log.info("Scanning project structure...")
            project_context = scanner.get_context_block()

            # Process sections sequentially
            log.info(f"\nProcessing {len(sections)} section(s)...\n")

            all_files = []
            succeeded = []
            failed = []

            for s in sections:
                component = s["component_name"]
                log.info(f"  ── {component} ──")

                r = await process_section(s, figma, builder, claude, project_context)

                if isinstance(r, Exception):
                    log.error(f"  ❌ {component}: {r}")
                    failed.append({"section": s, "error": str(r)})
                    airtable.update_status(s["id"], "failed")
                    continue

                if r["success"]:
                    log.info(f"  ✅ {component}")
                    all_files.extend(r["files"])
                    succeeded.append(s)
                    airtable.update_status(s["id"], "done")
                else:
                    log.error(f"  ❌ {component}: {r['error']}")
                    failed.append(r)
                    airtable.update_status(s["id"], "failed")

            log.info(f"\n  Sections: {len(succeeded)} done, {len(failed)} failed.")
            if failed:
                log.info("  💡 To retry failed sections: set their Status to 'retry' in Airtable and re-run the pipeline.")

            # Generate page.tsx for each unique Page Slug
            # IMPORTANT: Include ALL done sections for the page, not just current run.
            # This ensures retry of 1 section doesn't remove the other 11 from page.tsx.
            if succeeded:
                affected_slugs = set(s["page_slug"] for s in succeeded)

                for page_slug in affected_slugs:
                    # Fetch ALL done sections for this page from Airtable (sorted by Sort Order)
                    all_page_sections = airtable.get_done_sections_for_page(page_slug)
                    components = [s["component_name"] for s in all_page_sections]

                    if not components:
                        log.warning(f"  No done sections found for page '{page_slug or '/'}' — skipping page.tsx")
                        continue

                    log.info(f"\n  Building page.tsx for '{page_slug or '/'}' with {len(components)} section(s) (all done)...")

                    page_prompt = builder.build_page_prompt(
                        page_slug=page_slug,
                        component_names=components,
                    )

                    page_result = await claude.run(page_prompt)

                    if isinstance(page_result, Exception):
                        log.error(f"  ❌ Page '{page_slug}' failed: {page_result}")
                    elif page_result["success"]:
                        all_files.extend(page_result.get("files", []))
                        log.info(f"  ✅ Page: {page_prompt['output_path']}")
                    else:
                        log.error(f"  ❌ Page '{page_slug}' failed: {page_result['error']}")

            # Git push
            if all_files:
                commit_msg = f"feat: build {len(succeeded)} section(s), {len(all_files)} file(s)"
                log.info(f"\n  Pushing {len(all_files)} file(s) to GitHub...")
                await asyncio.to_thread(github.push, all_files, commit_msg)
                log.info("  Pushed to GitHub.")

            log.info(f"\n  {len(succeeded)} ok, {len(failed)} failed.")

    else:
        log.info("No pending sections found.")

    log.info("\n✅ Pipeline complete.")


if __name__ == "__main__":
    asyncio.run(run_pipeline())

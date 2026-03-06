"""
prompt_builder.py — Build prompts for Claude Code CLI

Each Airtable row = one section. Prompts are LEAN — task-specific only.
Project-wide coding standards come from .claude/rules/ (auto-loaded by CLI).
"""

import re
import logging
from pathlib import Path

log = logging.getLogger(__name__)


class PromptBuilder:
    def __init__(self, project_dir: str):
        self.project_dir = Path(project_dir).resolve()

    # ── Public API ────────────────────────────────────────────────────────────

    def build_section_prompt(
        self,
        section: dict,
        desktop_node: dict,
        mobile_node: dict | None,
        project_context: str,
    ) -> dict:
        """
        Build a prompt for one section.

        section: Airtable row data
        desktop_node: Figma node data for desktop
        mobile_node: Figma node data for mobile (or None)
        project_context: compact list of existing project files
        """
        component_name = section["component_name"].replace(".tsx", "")
        slug = self._slugify(component_name)
        output_path = f"src/components/sections/{component_name}.tsx"
        section_type = section.get("section_type", "New")
        instructions = section.get("instructions", "")

        desktop_info = self._describe_node(desktop_node)

        # ── Mobile block ──
        if mobile_node:
            mobile_block = f"""### Mobile Layout (Figma)
```
{self._describe_node(mobile_node)}
```
Match both desktop and mobile breakpoints. Use Tailwind responsive prefixes."""
        else:
            mobile_block = "### Mobile: Not provided — apply mobile-first responsive design per project rules."

        # ── Instructions block ──
        instructions_block = ""
        if instructions:
            instructions_block = f"\n## Instructions\n{instructions}\n"

        # ── Context block ──
        context_block = ""
        if project_context:
            context_block = f"\n{project_context}\n"

        # ── Type-specific prompt ──
        if section_type == "Existing":
            task_block = f"""## TASK — Update Existing Component

Read the existing file `{output_path}` first. Update it based on the Figma layout below.
Keep the existing component structure, props, and data file. Only change what the new design requires.
If the data file at `src/data/{slug}.ts` exists, update it too."""
        else:
            task_block = f"""## TASK — Create New Component

Build **`{component_name}`** section component.

**Output:**
- Component → `{output_path}`
- Data file → `src/data/{slug}.ts` (ALL static text, links, labels — zero hardcoded strings in JSX)

Check project context below. Reuse existing UI components/data. Follow .claude/rules/ for all coding standards."""

        return {
            "section_name": component_name,
            "component_name": component_name,
            "prompt": f"""{task_block}
{context_block}
---

### Desktop Layout (Figma)
```
{desktop_info}
```

{mobile_block}
{instructions_block}
Create the files. Data file first, then component.
""".strip(),
            "output_path": output_path,
            "commit_message": f"feat({slug}): {'update' if section_type == 'Existing' else 'add'} {component_name}",
            "figma_section": desktop_node,
        }

    def build_page_prompt(
        self,
        page_slug: str,
        component_names: list[str],
        page_name: str = "",
    ) -> dict:
        """Build a prompt to generate page.tsx composing all sections for a route."""
        if not page_slug or page_slug in ("", "/", "home"):
            page_path = "src/app/(home)/page.tsx"
            route_label = "/ (homepage)"
        else:
            clean_slug = page_slug.strip("/")
            page_path = f"src/app/{clean_slug}/page.tsx"
            route_label = f"/{clean_slug}"

        imports_block = "\n".join(
            f"import {{ {name.replace('.tsx', '')} }} from '@/components/sections/{name.replace('.tsx', '')}'"
            for name in component_names
        )

        prompt = f"""## TASK

Create the page file at `{page_path}` (route: `{route_label}`).

**Sections to import and compose (in this exact order):**

{imports_block}

**Requirements:** Server Component (no 'use client'), export Metadata with title, render sections in order above, no extra logic/state/wrappers.

Create the file at `{page_path}`.
"""

        return {
            "section_name": f"Page: {route_label}",
            "component_name": f"Page_{page_slug or 'home'}",
            "prompt": prompt.strip(),
            "output_path": page_path,
            "commit_message": f"feat: add page {route_label}",
        }

    # ── Internal ──────────────────────────────────────────────────────────────

    def _describe_node(self, node: dict) -> str:
        """Compact text description of a Figma node."""
        lines = [
            f"Name      : {node['name']}",
            f"Dimensions: {int(node.get('width', 0))}px × {int(node.get('height', 0))}px",
            f"Type      : {node['type']}",
        ]
        children = node.get("children", [])
        if children:
            lines.append(f"Layers ({len(children)}):")
            for child in children[:25]:
                bb = child.get("absoluteBoundingBox", {})
                lines.append(
                    f"  [{child.get('type', '?'):12s}] '{child.get('name', '')}'"
                    f"  {int(bb.get('width', 0))}×{int(bb.get('height', 0))}px"
                )
            if len(children) > 25:
                lines.append(f"  ... +{len(children) - 25} more layers")
        return "\n".join(lines)

    def _slugify(self, text: str) -> str:
        return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")

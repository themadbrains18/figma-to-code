"""
prompt_builder.py — Build prompts for Claude Code CLI

Each Airtable row = one section. Prompts are LEAN — task-specific only.
Project-wide coding standards come from .claude/rules/ (auto-loaded by CLI).
"""

import re
import logging
from pathlib import Path

log = logging.getLogger(__name__)


# ── Default prompt appended to EVERY section (new + existing) ─────────────────

DEFAULT_SECTION_PROMPT_NEW = """
---

FIGMA MCP WORKFLOW

Use the Figma URLs above to fetch design context via Figma MCP tools:
1. Call get_design_context with the Figma URL to get screenshot + reference code
2. Use the screenshot as the PRIMARY visual reference for pixel-perfect matching
3. Extract exact typography, spacing, color tokens from the design context
4. Also use the design data provided above (text content, color palette, layout)

---

GOAL

Build the component to match the Figma design **pixel-perfectly**.

Match EXACTLY — zero visual deviation:
• padding, margin, gap — use exact pixel values from Figma auto-layout (itemSpacing, padding)
• typography — match font-family, font-size, font-weight, line-height, letter-spacing exactly as in Figma
• colors — use design tokens from globals.css. If no token matches, create a CSS variable
• alignment, flex direction, justify, align-items — match Figma auto-layout precisely
• border-radius, shadows, opacity — match exactly
• image placement, aspect ratio, sizing — match exactly

---

IMAGES — CRITICAL

1. Use Figma MCP to **export ALL images** from the design (get_design_context returns asset download URLs)
2. Download each image and save to `/public/images/` with descriptive filenames
3. Use `next/image` with proper width, height, alt text for every image
4. Never use `<img>` tags. Never skip images — every image in the Figma must appear in the component
5. For background images, use CSS background-image or next/image with fill + object-cover

---

VIDEO ELEMENTS — CRITICAL

If a [VIDEO_THUMBNAIL], [VIDEO_ELEMENT], or "play" icon is detected in the layout:
1. Do NOT render the video thumbnail as a static `<img>` or `next/image` — it must be a functional video
2. Export the video thumbnail image from Figma and use it as a poster/cover
3. Implement as one of:
   a. `<video>` tag with poster image, controls, and a play button overlay
   b. YouTube/Vimeo embed iframe if the design suggests an external video
   c. A custom VideoPlayer component with thumbnail + play button → plays on click
4. The play icon from Figma should be an overlay button — clicking it starts the video
5. Save the thumbnail to `/public/images/` and use it as the poster frame

---

TECH STACK: Next.js (App Router) + TypeScript + Tailwind CSS

TAILWIND: Use utilities only. No hardcoded hex. Use project tokens from `globals.css`.
Container: max-w-[1216px] mx-auto px-4 sm:px-6 lg:px-8

RESPONSIVE: Mobile-first. sm=640 md=768 lg=1024 xl=1280.
Match both desktop and mobile Figma layouts.

FONTS: Use the exact font families from the Figma design. Ensure they are imported in the project (layout.tsx or globals.css). Match font-size, font-weight, line-height, letter-spacing precisely.
""".strip()

DEFAULT_SECTION_PROMPT_EXISTING = """
---

FIGMA MCP WORKFLOW

Use the Figma URLs above to fetch design context via Figma MCP tools:
1. Call get_design_context with the Figma URL to get screenshot + reference code
2. Compare the existing component with the Figma screenshot — identify ALL differences
3. Extract exact typography, spacing, color tokens from the design context
4. Also use the design data provided above (text content, color palette, layout)

---

GOAL

Update the existing component so it matches the Figma design **pixel-perfectly**.

Focus on fixing — zero visual deviation:
• padding, margin, gap — use exact pixel values from Figma auto-layout (itemSpacing, padding)
• typography — match font-family, font-size, font-weight, line-height, letter-spacing exactly as in Figma
• colors — use design tokens from globals.css
• alignment, flex direction, justify, align-items — match Figma auto-layout precisely
• border-radius, shadows, opacity — match exactly

Do NOT rewrite the component from scratch.
Preserve the existing structure, logic, and component hierarchy.

---

IMAGES — CRITICAL

1. Use Figma MCP to **export ALL images** from the design (get_design_context returns asset download URLs)
2. Download each image and save to `/public/images/` with descriptive filenames
3. Use `next/image` with proper width, height, alt text for every image
4. Never use `<img>` tags. Never skip images — every image in the Figma must appear in the component
5. For background images, use CSS background-image or next/image with fill + object-cover

---

VIDEO ELEMENTS — CRITICAL

If a [VIDEO_THUMBNAIL], [VIDEO_ELEMENT], or "play" icon is detected in the layout:
1. Do NOT render the video thumbnail as a static `<img>` or `next/image` — it must be a functional video
2. Export the video thumbnail image from Figma and use it as a poster/cover
3. Implement as one of:
   a. `<video>` tag with poster image, controls, and a play button overlay
   b. YouTube/Vimeo embed iframe if the design suggests an external video
   c. A custom VideoPlayer component with thumbnail + play button → plays on click
4. The play icon from Figma should be an overlay button — clicking it starts the video
5. Save the thumbnail to `/public/images/` and use it as the poster frame

---

PROPS & PAGE UPDATES — CRITICAL

If you change the component's props interface (add/remove/rename props):
1. Search the ENTIRE codebase for all files that import this component
2. Update EVERY usage to match the new props interface
3. This includes page.tsx files, layout files, and any parent components
4. Do NOT leave broken imports — every file must compile after your changes

---

TECH STACK: Next.js (App Router) + TypeScript + Tailwind CSS

TAILWIND: Use utilities only. No hardcoded hex. Use project tokens from `globals.css`.
Container: max-w-[1216px] mx-auto px-4 sm:px-6 lg:px-8

RESPONSIVE: Mobile-first. sm=640 md=768 lg=1024 xl=1280.
Match both desktop and mobile Figma layouts.

FONTS: Use the exact font families from the Figma design. Ensure they are imported in the project (layout.tsx or globals.css). Match font-size, font-weight, line-height, letter-spacing precisely.
""".strip()


class PromptBuilder:
    def __init__(self, project_dir: str, brand_name: str = ""):
        self.project_dir = Path(project_dir).resolve()
        self.brand_name = brand_name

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

        # ── Branding block ──
        branding_block = ""
        if self.brand_name:
            branding_block = f"\n## Brand\nBrand name: **{self.brand_name}** — use this wherever brand/company name appears in the design.\n"

        # Build Figma URL reference block
        desktop_url = section.get("desktop_url", "")
        mobile_url = section.get("mobile_url", "")
        figma_urls_block = f"Figma Desktop URL: {desktop_url}"
        if mobile_url:
            figma_urls_block += f"\nFigma Mobile URL: {mobile_url}"

        return {
            "section_name": component_name,
            "component_name": component_name,
            "prompt": f"""{task_block}
{branding_block}{context_block}
---

### Figma Reference
{figma_urls_block}

### Desktop Layout (Figma)
```
{desktop_info}
```

{mobile_block}
{instructions_block}
Create the files. Data file first, then component.

{DEFAULT_SECTION_PROMPT_EXISTING if section_type == "Existing" else DEFAULT_SECTION_PROMPT_NEW}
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
        """Rich text description of a Figma node including visual design properties."""
        lines = [
            f"Name      : {node['name']}",
            f"Dimensions: {int(node.get('width', 0))}px × {int(node.get('height', 0))}px",
            f"Type      : {node['type']}",
        ]

        # Auto-layout on root node
        if node.get("layoutMode"):
            lines.append(
                f"Layout    : {node['layoutMode']}, gap={node.get('itemSpacing', 0)}px, "
                f"padding=[{node.get('paddingTop',0)} {node.get('paddingRight',0)} "
                f"{node.get('paddingBottom',0)} {node.get('paddingLeft',0)}]"
            )

        # Background / fill color
        bg_hex = self._hex_from_rgba(node.get("backgroundColor"))
        if bg_hex:
            lines.append(f"Background: {bg_hex}")
        for fill in node.get("fills", []):
            if fill.get("visible", True) is False:
                continue
            fill_hex = self._hex_from_rgba(fill.get("color"))
            if fill.get("type") == "SOLID" and fill_hex:
                lines.append(f"Fill      : {fill_hex}")

        # Children detail (with visual properties)
        children = node.get("children", [])
        if children:
            lines.append(f"\nLayers ({len(children)}):")
            for child in children[:25]:
                lines.extend(self._describe_child(child, indent=2, depth=0))
            if len(children) > 25:
                lines.append(f"  ... +{len(children) - 25} more layers")

        # All text content (recursive)
        texts = self._collect_texts(node)
        if texts:
            lines.append("\nText Content:")
            for t in texts[:25]:
                lines.append(f'  "{t[:100]}"')

        # Color palette (recursive)
        colors = self._collect_colors(node)
        if colors:
            lines.append(f"\nColor Palette: {', '.join(colors[:12])}")

        # Font families used (recursive)
        fonts = self._collect_fonts(node)
        if fonts:
            lines.append(f"Fonts Used: {', '.join(fonts)}")

        # Image count (recursive)
        image_count = self._count_images(node)
        if image_count:
            lines.append(f"Images: {image_count} image(s) found — use Figma MCP to export all images")

        # Video detection (recursive)
        video_nodes = self._detect_videos(node)
        if video_nodes:
            lines.append(f"\n⚠️ VIDEO ELEMENT(S) DETECTED: {len(video_nodes)}")
            for vn in video_nodes:
                lines.append(f"  → '{vn}' — implement as functional video player, NOT a static image")

        return "\n".join(lines)

    def _describe_child(self, node: dict, indent: int = 2, depth: int = 0, max_depth: int = 2) -> list[str]:
        """Describe a child node with key visual properties."""
        lines = []
        prefix = " " * indent
        bb = node.get("absoluteBoundingBox", {})
        node_type = node.get("type", "?")
        name = node.get("name", "")
        w = int(bb.get("width", 0))
        h = int(bb.get("height", 0))

        line = f"{prefix}[{node_type:12s}] '{name}' {w}×{h}px"

        # Detect video pattern — name-based OR pattern-based
        name_lower = name.lower()
        name_keywords = ("video", "play", "player", "youtube", "vimeo", "embed")
        is_video_by_name = any(kw in name_lower for kw in name_keywords)

        # Pattern: IMAGE fill + child with icon/media/play/button name
        children = node.get("children", [])
        icon_keywords = ("icon", "media", "play", "button", "overlay")
        has_icon_child = any(
            any(kw in c.get("name", "").lower() for kw in icon_keywords)
            for c in children
        )
        has_image_fill = any(
            f.get("type") == "IMAGE" for f in node.get("fills", [])
            if f.get("visible", True) is not False
        )
        is_video = is_video_by_name or (has_image_fill and has_icon_child)

        # Fill info
        for fill in node.get("fills", []):
            if fill.get("visible", True) is False:
                continue
            if fill.get("type") == "SOLID":
                hex_c = self._hex_from_rgba(fill.get("color"))
                if hex_c:
                    line += f"  fill={hex_c}"
            elif fill.get("type") == "IMAGE":
                if is_video:
                    line += "  [VIDEO_THUMBNAIL]"
                else:
                    line += "  [IMAGE]"

        if is_video and "[VIDEO_THUMBNAIL]" not in line:
            line += "  [VIDEO_ELEMENT]"

        # Text content + full typography
        if node_type == "TEXT" and node.get("characters"):
            text = node["characters"][:60].replace("\n", " ")
            style = node.get("style", {})
            font_family = style.get("fontFamily", "")
            size = style.get("fontSize", "?")
            weight = style.get("fontWeight", 400)
            line_height_px = style.get("lineHeightPx", "")
            letter_spacing = style.get("letterSpacing", 0)
            font_info = f'{size}px w{weight}'
            if font_family:
                font_info = f'{font_family} {font_info}'
            if line_height_px:
                font_info += f' lh={line_height_px}px'
            if letter_spacing:
                font_info += f' ls={letter_spacing}px'
            line += f'  → "{text}" [{font_info}]'

        # Auto-layout
        if node.get("layoutMode"):
            line += f"  [AL:{node['layoutMode']} gap={node.get('itemSpacing', 0)}]"

        lines.append(line)

        # Recurse (limited depth)
        if depth < max_depth:
            children = node.get("children", [])
            for child in children[:8]:
                lines.extend(self._describe_child(child, indent + 2, depth + 1, max_depth))
            if len(children) > 8:
                lines.append(f"{' ' * (indent + 2)}... +{len(children) - 8} more")

        return lines

    def _collect_texts(self, node: dict, max_depth: int = 5) -> list[str]:
        """Recursively collect all text content from TEXT nodes."""
        texts = []
        if max_depth <= 0:
            return texts
        if node.get("type") == "TEXT" and node.get("characters"):
            text = node["characters"].strip()
            if text and len(text) >= 2:
                texts.append(text)
        for child in node.get("children", []):
            texts.extend(self._collect_texts(child, max_depth - 1))
        return texts

    def _collect_colors(self, node: dict, max_depth: int = 5) -> list[str]:
        """Recursively collect unique hex colors from fills."""
        colors = []
        if max_depth <= 0:
            return colors
        for fill in node.get("fills", []):
            if fill.get("visible", True) is False:
                continue
            if fill.get("type") == "SOLID" and fill.get("color"):
                hex_c = self._hex_from_rgba(fill["color"])
                if hex_c and hex_c not in colors:
                    colors.append(hex_c)
        for child in node.get("children", []):
            for c in self._collect_colors(child, max_depth - 1):
                if c not in colors:
                    colors.append(c)
        return colors

    def _collect_fonts(self, node: dict, max_depth: int = 5) -> list[str]:
        """Recursively collect unique font families from TEXT nodes."""
        fonts = []
        if max_depth <= 0:
            return fonts
        if node.get("type") == "TEXT":
            style = node.get("style", {})
            family = style.get("fontFamily", "")
            if family and family not in fonts:
                fonts.append(family)
        for child in node.get("children", []):
            for f in self._collect_fonts(child, max_depth - 1):
                if f not in fonts:
                    fonts.append(f)
        return fonts

    def _detect_videos(self, node: dict, max_depth: int = 5) -> list[str]:
        """
        Recursively detect video elements using TWO strategies:

        1. Name-based: node name contains video/play/player/youtube/vimeo/embed/media
        2. Pattern-based: a frame has an IMAGE fill (thumbnail) AND a small child
           with "icon"/"media"/"play" in name → video with play button overlay

        This catches designs where nodes are named generically (e.g. "Frame 1707481285"
        with child "Media / Icon" as play button).
        """
        videos = []
        if max_depth <= 0:
            return videos

        name_lower = node.get("name", "").lower()
        children = node.get("children", [])

        # Strategy 1: Name-based keywords
        name_keywords = ("video", "play", "player", "youtube", "vimeo", "embed")
        name_match = any(kw in name_lower for kw in name_keywords)

        # Strategy 2: Pattern-based — IMAGE fill + child with icon/media/play name
        has_image_fill = any(
            f.get("type") == "IMAGE"
            for f in node.get("fills", [])
            if f.get("visible", True) is not False
        )
        icon_keywords = ("icon", "media", "play", "button", "overlay")
        has_icon_child = any(
            any(kw in c.get("name", "").lower() for kw in icon_keywords)
            for c in children
        )
        pattern_match = has_image_fill and has_icon_child

        if name_match or pattern_match:
            # Confirm it's video-like (has image or icon child, not just a text node)
            if has_image_fill or has_icon_child:
                videos.append(node.get("name", ""))

        for child in children:
            videos.extend(self._detect_videos(child, max_depth - 1))
        return videos

    def _count_images(self, node: dict, max_depth: int = 5) -> int:
        """Recursively count IMAGE fills in the node tree."""
        count = 0
        if max_depth <= 0:
            return count
        for fill in node.get("fills", []):
            if fill.get("type") == "IMAGE":
                count += 1
        for child in node.get("children", []):
            count += self._count_images(child, max_depth - 1)
        return count

    def _hex_from_rgba(self, color: dict | None) -> str | None:
        """Convert Figma RGBA color dict to hex string. Returns None for black/missing."""
        if not color:
            return None
        r, g, b = color.get("r", 0), color.get("g", 0), color.get("b", 0)
        hex_c = "#{:02X}{:02X}{:02X}".format(int(r * 255), int(g * 255), int(b * 255))
        if hex_c == "#000000" and (r + g + b) == 0:
            return None
        return hex_c

    def _slugify(self, text: str) -> str:
        return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")

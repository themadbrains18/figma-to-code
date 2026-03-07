"""
section_cache.py — Track Figma section fingerprints to detect design changes

Stores a JSON cache of what Figma structure was used to build each component.
On re-run, compares the NEW Figma section with the cached one.
  - similarity >= 0.90 → skip (design hasn't changed meaningfully)
  - similarity <  0.90 → rebuild (design is different enough)

Cache file: .sections-cache.json (in automation dir, git-ignored)
"""

import json
import logging
from pathlib import Path
from prompt_builder import DEFAULT_SECTION_PROMPT_EXISTING

log = logging.getLogger(__name__)

CACHE_FILE = ".sections-cache.json"
SIMILARITY_THRESHOLD = 0.90  # 90% similar → skip, below → rebuild


class SectionCache:
    def __init__(self, cache_dir: str | None = None):
        if cache_dir:
            self._path = Path(cache_dir) / CACHE_FILE
        else:
            self._path = Path(__file__).parent / CACHE_FILE
        self._data: dict = self._load()

    # ── Public API ────────────────────────────────────────────────────────────

    def should_rebuild(self, component_name: str, figma_section: dict) -> tuple[bool, float, str]:
        """
        Decide whether a section needs to be rebuilt.

        Returns: (should_rebuild, similarity_score, reason)
          - True,  0.0, "new"        → file never built before
          - True,  0.3, "redesigned" → design changed significantly
          - False, 0.95, "unchanged" → design is the same / very similar
        """
        fingerprint = self._fingerprint(figma_section)
        cached = self._data.get(component_name)

        if not cached:
            return True, 0.0, "new"

        similarity = self._compare(cached, fingerprint)

        if similarity >= SIMILARITY_THRESHOLD:
            return False, similarity, "unchanged"
        else:
            return True, similarity, "redesigned"

    def mark_built(self, component_name: str, figma_section: dict) -> None:
        """Record that this component was built from this Figma section."""
        self._data[component_name] = self._fingerprint(figma_section)
        self._save()

    def rename_entry(self, old_name: str, new_name: str) -> None:
        """Rename a cache entry (structural + visual) from old_name to new_name."""
        if old_name in self._data:
            self._data[new_name] = self._data.pop(old_name)
        visual_key = f"_visual_{old_name}"
        if visual_key in self._data:
            self._data[f"_visual_{new_name}"] = self._data.pop(visual_key)
        self._save()

    @staticmethod
    def is_generic_name(name: str) -> bool:
        """Check if a component name is a generic Figma auto-name like 'Frame1707481432'."""
        import re
        return bool(re.match(
            r'^(Frame|Group|Rectangle|Vector|Ellipse|Component)\d+$', name
        ))

    def find_similar_section(
        self, figma_section: dict, threshold: float = 0.70
    ) -> tuple[str | None, float]:
        """
        Compare a new Figma section against ALL cached (already-built) sections.

        Returns: (matched_component_name, similarity_score)
          - ("HeroSection", 0.85)  → reusable match found
          - (None, 0.0)            → no match, build from scratch

        A threshold of 0.70 means: same layout structure (child types, count,
        height) but content (text, images, colors) can differ.
        """
        if not self._data:
            return None, 0.0

        fingerprint = self._fingerprint(figma_section)

        best_name = None
        best_score = 0.0

        for component_name, cached_fp in self._data.items():
            score = self._compare(cached_fp, fingerprint)
            if score > best_score:
                best_score = score
                best_name = component_name

        if best_score >= threshold:
            return best_name, best_score
        return None, best_score

    def detect_changes(self, component_name: str, new_section: dict) -> dict:
        """
        Compare a new Figma section against a cached one and detect visual changes.

        Returns:
          {
            "changes": ["Background color changed", "Image changed", ...],
            "colors_old": ["#1A1A2E", ...],
            "colors_new": ["#2D1B69", ...],
            "texts_old": ["Old heading", ...],
            "texts_new": ["New heading", ...],
            "has_image_changes": True/False,
            "has_color_changes": True/False,
            "has_text_changes": True/False,
            "has_dimension_changes": True/False,
            "instruction": "Claude-ready instruction string"
          }
        """
        cached_fp = self._data.get(component_name, {})
        changes = []
        colors_old = []
        colors_new = []
        texts_old = []
        texts_new = []
        has_image = False
        has_color = False
        has_text = False
        has_dimension = False

        # ── Dimension changes ─────────────────────────────────────────────
        new_h = int(new_section.get("height", 0))
        old_h = cached_fp.get("height", 0)
        if old_h and new_h and abs(new_h - old_h) > 20:
            changes.append(f"Height changed: {old_h}px → {new_h}px")
            has_dimension = True

        # ── Extract visual data from new section ──────────────────────────
        new_colors = self._extract_colors(new_section)
        new_texts = self._extract_texts(new_section)
        new_images = self._extract_images(new_section)

        # ── Extract visual data from cached section (stored separately) ───
        cached_key = f"_visual_{component_name}"
        cached_visual = self._data.get(cached_key, {})
        old_colors = cached_visual.get("colors", [])
        old_texts = cached_visual.get("texts", [])
        old_images = cached_visual.get("images", [])

        # ── Color comparison ──────────────────────────────────────────────
        new_color_set = set(new_colors)
        old_color_set = set(old_colors)
        added_colors = new_color_set - old_color_set
        removed_colors = old_color_set - new_color_set
        if added_colors or removed_colors:
            has_color = True
            if removed_colors and added_colors:
                changes.append(f"Colors changed: {', '.join(sorted(removed_colors))} → {', '.join(sorted(added_colors))}")
            elif added_colors:
                changes.append(f"New colors: {', '.join(sorted(added_colors))}")
            colors_old = sorted(removed_colors)
            colors_new = sorted(added_colors)

        # ── Image comparison ──────────────────────────────────────────────
        new_img_set = set(new_images)
        old_img_set = set(old_images)
        if new_img_set != old_img_set:
            has_image = True
            diff = len(new_img_set - old_img_set)
            changes.append(f"{diff or len(new_images)} image(s) changed or replaced")

        # ── Text comparison ───────────────────────────────────────────────
        for i, new_t in enumerate(new_texts[:10]):
            if i < len(old_texts):
                if new_t != old_texts[i]:
                    has_text = True
                    changes.append(f'Text changed: "{old_texts[i][:40]}" → "{new_t[:40]}"')
                    texts_old.append(old_texts[i])
                    texts_new.append(new_t)
            else:
                has_text = True
                changes.append(f'New text: "{new_t[:50]}"')
                texts_new.append(new_t)

        # ── If no cached visual data, just note visual differences ────────
        if not cached_visual:
            changes = []
            if new_colors:
                has_color = True
                changes.append(f"Uses colors: {', '.join(new_colors[:6])}")
                colors_new = new_colors[:6]
            if new_images:
                has_image = True
                changes.append(f"Contains {len(new_images)} image(s)")
            if new_texts:
                has_text = True
                changes.append(f"Contains text: {', '.join(t[:30] for t in new_texts[:3])}")

        # ── Build Claude instruction ──────────────────────────────────────
        instruction = self._build_change_instruction(
            component_name=component_name,
            changes=changes,
            has_color=has_color,
            has_image=has_image,
            has_text=has_text,
            has_dimension=has_dimension,
            new_colors=new_colors,
        )

        # ── Save visual data for future comparison ────────────────────────
        self._data[cached_key] = {
            "colors": new_colors,
            "texts": new_texts[:20],
            "images": new_images,
        }
        self._save()

        return {
            "changes": changes,
            "colors_old": colors_old,
            "colors_new": colors_new,
            "texts_old": texts_old,
            "texts_new": texts_new,
            "has_image_changes": has_image,
            "has_color_changes": has_color,
            "has_text_changes": has_text,
            "has_dimension_changes": has_dimension,
            "instruction": instruction,
        }

    # ── Visual extraction helpers ─────────────────────────────────────────────

    def _extract_colors(self, node: dict, max_depth: int = 3) -> list[str]:
        """Extract unique hex colors from fills, recursively."""
        colors = []
        if max_depth <= 0:
            return colors

        for fill in node.get("fills", []):
            if fill.get("type") == "SOLID" and fill.get("color"):
                c = fill["color"]
                hex_color = "#{:02X}{:02X}{:02X}".format(
                    int(c.get("r", 0) * 255),
                    int(c.get("g", 0) * 255),
                    int(c.get("b", 0) * 255),
                )
                if hex_color not in colors and hex_color != "#000000":
                    colors.append(hex_color)

        # Also check backgroundColor
        bg = node.get("backgroundColor", {})
        if bg and bg.get("r", 0) + bg.get("g", 0) + bg.get("b", 0) > 0:
            hex_bg = "#{:02X}{:02X}{:02X}".format(
                int(bg.get("r", 0) * 255),
                int(bg.get("g", 0) * 255),
                int(bg.get("b", 0) * 255),
            )
            if hex_bg not in colors:
                colors.append(hex_bg)

        for child in node.get("children", []):
            colors.extend(c for c in self._extract_colors(child, max_depth - 1) if c not in colors)

        return colors[:20]  # cap

    def _extract_texts(self, node: dict, max_depth: int = 3) -> list[str]:
        """Extract text content from TEXT nodes, recursively."""
        texts = []
        if max_depth <= 0:
            return texts

        if node.get("type") == "TEXT" and node.get("characters"):
            text = node["characters"].strip()
            if text and len(text) >= 2:
                texts.append(text)

        for child in node.get("children", []):
            texts.extend(self._extract_texts(child, max_depth - 1))

        return texts[:20]  # cap

    def _extract_images(self, node: dict, max_depth: int = 3) -> list[str]:
        """Extract image references from IMAGE fills, recursively."""
        images = []
        if max_depth <= 0:
            return images

        for fill in node.get("fills", []):
            if fill.get("type") == "IMAGE" and fill.get("imageRef"):
                images.append(fill["imageRef"])

        for child in node.get("children", []):
            images.extend(self._extract_images(child, max_depth - 1))

        return images

    def _build_change_instruction(
        self, component_name: str, changes: list[str],
        has_color: bool, has_image: bool, has_text: bool,
        has_dimension: bool, new_colors: list[str],
    ) -> str:
        """Build a Claude-ready instruction for updating an existing component."""
        parts = [
            f"UPDATE the existing component `{component_name}.tsx`.",
            f"This is a VARIANT of an existing section — same layout, different content.",
            "",
            "## Changes Detected:",
        ]
        for c in changes:
            parts.append(f"  - {c}")

        parts.append("")
        parts.append("## Instructions:")

        if has_color:
            parts.append("  - Update all background colors and accent colors to match the new Figma design")
            if new_colors:
                parts.append(f"  - New color palette: {', '.join(new_colors[:8])}")

        if has_image:
            parts.append("  - Replace images/photos with the ones from the new Figma section")
            parts.append("  - Use the Figma MCP to fetch exact image URLs")

        if has_text:
            parts.append("  - Update text content to match the new design")

        if has_dimension:
            parts.append("  - Adjust section height/spacing to match new dimensions")

        if not (has_color or has_image or has_text or has_dimension):
            parts.append("  - Review the Figma design and apply any visual differences")

        # ── Props-based architecture ──────────────────────────────────────
        parts.append("")
        parts.append("## IMPORTANT — Props Architecture:")
        parts.append("  All visual data that differs from the original MUST be passed as component props.")
        parts.append("  The parent/page component controls the data; this component only renders it.")
        parts.append("")
        parts.append("  Rules:")

        if has_color:
            parts.append("  - Define props for colors (e.g. `bgColor`, `accentColor`) with the NEW colors as default values")

        if has_image:
            parts.append("  - Define props for images (e.g. `heroImage`, `galleryImages`) with mock/placeholder URLs as defaults")

        if has_text:
            parts.append("  - Define props for all text content (e.g. `heading`, `subheading`, `description`) with the NEW text as defaults")

        if has_dimension:
            parts.append("  - Define props for spacing/height if they differ (e.g. `sectionHeight`, `gap`)")

        parts.append("  - Every prop MUST have a sensible default value (mock data) so the component works standalone without breaking")
        parts.append("  - Use TypeScript interface for props: `interface {component}Props {{ ... }}`".format(component=component_name))
        parts.append("  - Parent component passes props to customize; component renders with defaults if no props given")
        parts.append("")
        parts.append("  Example pattern:")
        parts.append("  ```tsx")
        parts.append(f"  interface {component_name}Props {{")
        if has_color:
            parts.append(f'    bgColor?: string;')
        if has_image:
            parts.append(f'    heroImage?: string;')
        if has_text:
            parts.append(f'    heading?: string;')
        parts.append(f"  }}")
        parts.append(f"")
        parts.append(f"  const {component_name} = ({{")
        if has_color:
            parts.append(f'    bgColor = "{new_colors[0] if new_colors else "#FFFFFF"}",')
        if has_image:
            parts.append(f'    heroImage = "/images/placeholder.jpg",')
        if has_text:
            parts.append(f'    heading = "Default Heading Text",')
        parts.append(f"  }}: {component_name}Props) => {{")
        parts.append(f"    // ... render using props")
        parts.append(f"  }}")
        parts.append("  ```")

        parts.append("")
        parts.append("DO NOT change the component structure or layout.")
        parts.append("ONLY change visual properties: colors, images, text, spacing.")
        parts.append("ENSURE the component does not break — all props must have mock defaults.")
        parts.append("")
        parts.append(DEFAULT_SECTION_PROMPT_EXISTING)

        return "\n".join(parts)

    # ── Fingerprinting ────────────────────────────────────────────────────────

    def _fingerprint(self, section: dict) -> dict:
        """
        Extract a structural fingerprint from a Figma section.
        Captures: dimensions, layer count, layer names, layer types.
        """
        children = section.get("children", [])
        return {
            "name": section.get("name", ""),
            "width": int(section.get("width", 0)),
            "height": int(section.get("height", 0)),
            "child_count": len(children),
            "child_names": sorted(c.get("name", "") for c in children),
            "child_types": sorted(c.get("type", "") for c in children),
        }

    # ── Similarity ────────────────────────────────────────────────────────────

    def _compare(self, cached: dict, current: dict) -> float:
        """
        Compare two fingerprints and return similarity score 0.0 → 1.0.

        Weights:
          40% — child layer names (Jaccard similarity)
          20% — child layer types (Jaccard similarity)
          20% — child count ratio
          20% — height ratio (width usually fixed at 1440px)
        """
        name_sim = self._jaccard(
            set(cached.get("child_names", [])),
            set(current.get("child_names", [])),
        )

        type_sim = self._jaccard(
            set(cached.get("child_types", [])),
            set(current.get("child_types", [])),
        )

        # Child count similarity
        cc = cached.get("child_count", 0)
        nc = current.get("child_count", 0)
        if cc == 0 and nc == 0:
            count_sim = 1.0
        elif cc == 0 or nc == 0:
            count_sim = 0.0
        else:
            count_sim = min(cc, nc) / max(cc, nc)

        # Height similarity (width is usually 1440 for all desktop)
        ch = cached.get("height", 0)
        nh = current.get("height", 0)
        if ch == 0 and nh == 0:
            height_sim = 1.0
        elif ch == 0 or nh == 0:
            height_sim = 0.0
        else:
            height_sim = min(ch, nh) / max(ch, nh)

        return (name_sim * 0.40) + (type_sim * 0.20) + (count_sim * 0.20) + (height_sim * 0.20)

    def _jaccard(self, set_a: set, set_b: set) -> float:
        """Jaccard similarity: |A ∩ B| / |A ∪ B|"""
        if not set_a and not set_b:
            return 1.0
        union = set_a | set_b
        if not union:
            return 1.0
        return len(set_a & set_b) / len(union)

    # ── Persistence ───────────────────────────────────────────────────────────

    def _load(self) -> dict:
        if self._path.exists():
            try:
                return json.loads(self._path.read_text())
            except (json.JSONDecodeError, OSError):
                log.warning(f"  Cache file corrupt, starting fresh: {self._path}")
                return {}
        return {}

    def _save(self) -> None:
        try:
            self._path.write_text(json.dumps(self._data, indent=2, ensure_ascii=False))
        except OSError as e:
            log.warning(f"  Could not save cache: {e}")

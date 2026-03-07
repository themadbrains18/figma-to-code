"""
figma_client.py — Fetch Figma node data for a specific section

Each Airtable row has a Figma URL pointing to a specific section node.
We fetch that node directly — no need to extract children as sections.
"""

import re
import requests
import logging
from urllib.parse import urlparse, parse_qs

log = logging.getLogger(__name__)

FIGMA_API = "https://api.figma.com/v1"


class FigmaClient:
    def __init__(self, token: str):
        self.headers = {"X-Figma-Token": token}

    def get_node(self, figma_url: str) -> dict:
        """
        Fetch a single Figma node (the section itself).

        Returns:
          {
            "id":       "764:32407",
            "name":     "Hero Section",
            "type":     "FRAME",
            "width":    1440,
            "height":   900,
            "children": [...]
          }
        """
        file_key, node_id = self._parse_url(figma_url)
        if not file_key or not node_id:
            raise ValueError(f"Could not parse Figma URL (need file key + node-id): {figma_url}")

        url = f"{FIGMA_API}/files/{file_key}/nodes"
        params = {"ids": node_id}
        resp = requests.get(url, headers=self.headers, params=params)
        resp.raise_for_status()

        data = resp.json()
        node = data["nodes"].get(node_id, {}).get("document")
        if not node:
            raise ValueError(f"Node {node_id} not found in file {file_key}")

        bb = node.get("absoluteBoundingBox", {})

        result = {
            "id": node["id"],
            "name": node.get("name", ""),
            "type": node.get("type", "FRAME"),
            "width": bb.get("width", 0),
            "height": bb.get("height", 0),
            "children": node.get("children", []),
            # Visual properties — needed for prompt building
            "fills": node.get("fills", []),
            "backgroundColor": node.get("backgroundColor"),
            "layoutMode": node.get("layoutMode"),
            "paddingTop": node.get("paddingTop", 0),
            "paddingRight": node.get("paddingRight", 0),
            "paddingBottom": node.get("paddingBottom", 0),
            "paddingLeft": node.get("paddingLeft", 0),
            "itemSpacing": node.get("itemSpacing", 0),
        }

        log.info(f"  Figma node: '{result['name']}' ({int(result['width'])}x{int(result['height'])}px)")
        return result

    def get_sections_from_page(self, figma_url: str) -> list[dict]:
        """
        Fetch a Figma page/frame node and extract all direct child frames as sections.

        Returns list of:
          {
            "name":        "Hero Section",
            "node_id":     "764:32410",
            "width":       1440,
            "height":      900,
            "type":        "FRAME",
            "figma_url":   "https://www.figma.com/design/<file_key>/<slug>?node-id=764-32410&m=dev"
          }
        """
        file_key, node_id = self._parse_url(figma_url)
        if not file_key or not node_id:
            raise ValueError(f"Could not parse Figma URL (need file key + node-id): {figma_url}")

        # Extract file name slug from original URL for full URLs
        file_slug = self._extract_file_slug(figma_url)

        url = f"{FIGMA_API}/files/{file_key}/nodes"
        params = {"ids": node_id}
        resp = requests.get(url, headers=self.headers, params=params)
        resp.raise_for_status()

        data = resp.json()
        node = data["nodes"].get(node_id, {}).get("document")
        if not node:
            raise ValueError(f"Node {node_id} not found in file {file_key}")

        log.info(f"  Page node: '{node.get('name', '')}' — extracting child sections...")

        sections = []
        children = node.get("children", [])
        used_names = set()  # track to avoid duplicate component names

        for child in children:
            child_type = child.get("type", "")
            # Only pick FRAME, COMPONENT, SECTION type children (skip text, vectors, etc.)
            if child_type not in ("FRAME", "COMPONENT", "SECTION", "COMPONENT_SET"):
                continue

            child_id = child.get("id", "")
            child_name = child.get("name", "")
            bb = child.get("absoluteBoundingBox", {})

            # Build FULL Figma URL with file name slug
            url_node_id = child_id.replace(":", "-")
            section_url = (
                f"https://www.figma.com/design/{file_key}"
                f"{file_slug}"
                f"?node-id={url_node_id}&m=dev"
            )

            # Generate smart component name
            component_name = self._to_component_name(child_name, child, used_names)
            used_names.add(component_name)

            sections.append({
                "name": child_name,
                "component_name": component_name,
                "node_id": child_id,
                "width": int(bb.get("width", 0)),
                "height": int(bb.get("height", 0)),
                "y_position": bb.get("y", 0),  # for sorting
                "type": child_type,
                "children": child.get("children", []),  # needed for structural fingerprinting
                "figma_url": section_url,
            })

        # Sort by Y position (top to bottom) to match Figma visual order
        sections.sort(key=lambda s: s.get("y_position", 0))

        log.info(f"  Found {len(sections)} section(s) in page.")
        return sections

    # ── Helpers ──────────────────────────────────────────────────────────────

    def _to_component_name(self, name: str, node: dict, used_names: set) -> str:
        """
        Generate a meaningful PascalCase component name (max 40 chars).

        Rules:
          1. If name is already meaningful (not "Frame 12345") → PascalCase it
          2. If name is generic → look at children for first TEXT node content
          3. If no text → generate name from structure (e.g. ImageGallery, ContentGrid)
          4. Truncate to 40 chars at a word boundary
          5. Ensure uniqueness with a suffix if needed
        """
        # Check if it's a generic Figma name like "Frame 1707481433"
        if self._is_generic_name(name):
            # Try to extract a meaningful name from children (deeper search)
            text = self._extract_text_from_children(node, max_depth=5)
            if text:
                name = text
            else:
                # Fallback: generate a descriptive name from child structure
                name = self._generate_name_from_structure(node)

        component = self._pascal_case(name)

        # Truncate to 40 chars at word boundary (split on uppercase)
        if len(component) > 40:
            # Split PascalCase into words, rebuild until we hit 40
            words = re.findall(r'[A-Z][a-z]*', component)
            result = ""
            for word in words:
                if len(result + word) > 40:
                    break
                result += word
            component = result or component[:40]

        # Add "Section" suffix if the name is too short or generic
        if len(component) < 4:
            component = component + "Section"

        # Ensure uniqueness
        base = component
        counter = 2
        while component in used_names:
            suffix = str(counter)
            component = base[:40 - len(suffix)] + suffix
            counter += 1

        return component

    def _is_generic_name(self, name: str) -> bool:
        """Check if name is a generic Figma auto-name like 'Frame 1707481433'."""
        return bool(re.match(r'^(Frame|Group|Rectangle|Vector|Ellipse|Component)\s*\d*$', name, re.IGNORECASE))

    def _extract_text_from_children(self, node: dict, max_depth: int = 3) -> str | None:
        """
        Walk through children (up to max_depth) to find the first meaningful TEXT node.
        Returns the text content or None.
        """
        if max_depth <= 0:
            return None

        children = node.get("children", [])
        for child in children:
            # Check if this is a text node with content
            if child.get("type") == "TEXT":
                text = child.get("characters", "").strip()
                # Skip very short text (like "01", icons, etc.)
                if text and len(text) >= 3 and not text.isdigit():
                    return text

            # Check child name if it's meaningful
            child_name = child.get("name", "")
            if child_name and not self._is_generic_name(child_name) and len(child_name) >= 3:
                return child_name

            # Recurse into children
            result = self._extract_text_from_children(child, max_depth - 1)
            if result:
                return result

        return None

    def _generate_name_from_structure(self, node: dict) -> str:
        """
        Generate a descriptive name from the section's child structure.
        Used as a fallback when no text content is found.
        """
        children = node.get("children", [])
        if not children:
            bb = node.get("absoluteBoundingBox", {})
            h = int(node.get("height", bb.get("height", 0)))
            if h > 800:
                return "FullScreenBanner"
            return "ContentBlock"

        types = [c.get("type", "") for c in children]
        child_count = len(children)

        # Check for images
        has_image = False
        for c in children:
            for f in c.get("fills", []):
                if f.get("type") == "IMAGE":
                    has_image = True
                    break
            if has_image:
                break

        # Check for groups/nested structure
        has_group = "GROUP" in types
        has_vector = "VECTOR" in types

        # Generate descriptive name based on structure
        if has_image and child_count >= 3:
            return "ImageGallerySection"
        elif has_image:
            return "ImageDisplaySection"
        elif has_group and has_vector:
            return "IllustrationSection"
        elif child_count >= 4:
            return "ContentGridSection"
        elif child_count >= 2:
            return "ContentBlockSection"
        else:
            return "FeatureSection"

    def _pascal_case(self, text: str) -> str:
        """Convert any text to PascalCase, stripping special chars."""
        # Remove apostrophes first (Client's → Clients)
        clean = text.replace("'", "").replace("'", "")
        # Remove remaining special characters, keep letters, numbers, spaces
        clean = re.sub(r'[^a-zA-Z0-9\s]', ' ', clean)
        # Split into words, capitalize each, join
        words = clean.split()
        pascal = "".join(word.capitalize() for word in words if word)
        # Remove any leading digits
        pascal = re.sub(r'^\d+', '', pascal)
        return pascal or "Section"

    def _parse_url(self, url: str) -> tuple[str | None, str | None]:
        """Extract file_key and optional node_id from a Figma URL."""
        match = re.search(r"/(?:file|design)/([a-zA-Z0-9]+)", url)
        file_key = match.group(1) if match else None

        parsed = urlparse(url)
        qs = parse_qs(parsed.query)
        node_id = qs.get("node-id", [None])[0]
        if node_id:
            node_id = node_id.replace("-", ":")

        return file_key, node_id

    def _extract_file_slug(self, url: str) -> str:
        """
        Extract the file name slug from a Figma URL.
        e.g. from '/design/FxRloHecCCq85wbx6oKTDN/Glamour-Salon---Ladies--Hair-Salon-Business-Website-Figma-UI-Kit?...'
        returns '/Glamour-Salon---Ladies--Hair-Salon-Business-Website-Figma-UI-Kit'
        """
        parsed = urlparse(url)
        path = parsed.path  # e.g. /design/FxRloHecCCq85wbx6oKTDN/Glamour-Salon---...
        parts = path.split("/")
        # parts: ['', 'design', 'FxRloHecCCq85wbx6oKTDN', 'Glamour-Salon---...']
        if len(parts) >= 4:
            return f"/{parts[3]}"
        return ""

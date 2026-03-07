"""
airtable_client.py — Interact with Airtable REST API

Expected Airtable table columns:
  - Name            (Single line text)   — Screen/section name e.g. "Hero Section"
  - Desktop URL     (URL)                — Figma URL pointing to specific node (desktop)
  - Mobile URL      (URL)                — Figma URL pointing to specific node (mobile)
  - Status          (Single select)      — pending | processing | done | failed | retry
  - Type            (Single select)      — Page | Section
  - Section Prompt  (Long text)          — Instructions for Claude
  - Page Slug       (Single line text)   — Route e.g. "/" or "/about"
  - Section Type    (Single select)      — New | Existing
  - Component Name  (Single line text)   — e.g. "HeroSection.tsx"
  - Sort Order      (Number)             — Section position on page (1, 2, 3...)
"""

import requests
import logging

log = logging.getLogger(__name__)

AIRTABLE_API = "https://api.airtable.com/v0"

FIELDS = [
    "Name",
    "Desktop URL",
    "Mobile URL",
    "Status",
    "Type",
    "Section Prompt",
    "Page Slug",
    "Section Type",
    "Component Name",
    "Sort Order",
]


class AirtableClient:
    def __init__(self, token: str, base_id: str, table_name: str):
        self.base_id = base_id
        self.table_name = table_name
        self.headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        }
        self._base_url = f"{AIRTABLE_API}/{base_id}/{requests.utils.quote(table_name, safe='')}"

    # ── Public API ───────────────────────────────────────────────────────────

    def get_pending_pages(self) -> list[dict]:
        """Fetch all records where Status = 'pending' or 'retry' AND Type = 'Page'."""
        params = {
            "filterByFormula": "AND(OR({Status} = 'pending', {Status} = 'retry'), {Type} = 'Page')",
            "fields[]": FIELDS,
        }
        records = self._fetch_all(params)

        pages = []
        for record in records:
            fields = record.get("fields", {})
            name = fields.get("Name", "").strip()
            desktop_url = fields.get("Desktop URL", "").strip() or None

            if not name or not desktop_url:
                log.warning(f"Skipping Page record {record['id']} — missing Name or Desktop URL")
                continue

            pages.append({
                "id": record["id"],
                "name": name,
                "desktop_url": desktop_url,
                "mobile_url": fields.get("Mobile URL", "").strip() or None,
                "page_slug": fields.get("Page Slug", "").strip(),
            })

        log.info(f"Airtable → {len(pages)} pending page(s) found.")
        return pages

    def get_pending_sections(self) -> list[dict]:
        """Fetch all records where Status = 'pending' or 'retry' AND Type = 'Section', sorted by Sort Order."""
        params = {
            "filterByFormula": "AND(OR({Status} = 'pending', {Status} = 'retry'), {Type} = 'Section')",
            "fields[]": FIELDS,
            "sort[0][field]": "Sort Order",
            "sort[0][direction]": "asc",
        }
        records = self._fetch_all(params)

        sections = []
        for record in records:
            fields = record.get("fields", {})
            name = fields.get("Name", "").strip()
            desktop_url = fields.get("Desktop URL", "").strip() or None
            component_name = fields.get("Component Name", "").strip()

            if not name or not desktop_url or not component_name:
                log.warning(
                    f"Skipping Section record {record['id']} — "
                    f"missing Name, Desktop URL, or Component Name"
                )
                continue

            sections.append({
                "id": record["id"],
                "name": name,
                "desktop_url": desktop_url,
                "mobile_url": fields.get("Mobile URL", "").strip() or None,
                "page_slug": fields.get("Page Slug", "").strip(),
                "instructions": fields.get("Section Prompt", "").strip(),
                "section_type": fields.get("Section Type", "New").strip(),
                "component_name": component_name,
                "sort_order": fields.get("Sort Order", 999),
            })

        # Double-sort in Python as fallback (Airtable sort may not work if field missing)
        sections.sort(key=lambda s: s.get("sort_order", 999))

        log.info(f"Airtable → {len(sections)} pending section(s) found.")
        return sections

    def create_section_rows(self, sections: list[dict]) -> list[str]:
        """
        Batch-create Section rows in Airtable.

        Each section dict should have:
          - name, desktop_url, page_slug (at minimum)

        Airtable allows max 10 records per POST request, so we batch.
        Returns list of created record IDs.
        """
        created_ids = []

        # Process in batches of 10 (Airtable limit)
        for i in range(0, len(sections), 10):
            batch = sections[i : i + 10]

            records = []
            for s in batch:
                fields = {
                    "Name": s["name"],
                    "Desktop URL": s["desktop_url"],
                    "Status": "pending",
                    "Type": "Section",
                    "Section Type": s.get("section_type", "New"),
                }
                if s.get("component_name"):
                    fields["Component Name"] = s["component_name"]
                if s.get("section_prompt"):
                    fields["Section Prompt"] = s["section_prompt"]
                if s.get("page_slug"):
                    fields["Page Slug"] = s["page_slug"]
                if s.get("mobile_url"):
                    fields["Mobile URL"] = s["mobile_url"]
                if s.get("sort_order") is not None:
                    fields["Sort Order"] = s["sort_order"]

                records.append({"fields": fields})

            payload = {"records": records}
            resp = requests.post(self._base_url, headers=self.headers, json=payload)
            resp.raise_for_status()

            data = resp.json()
            for rec in data.get("records", []):
                created_ids.append(rec["id"])

        log.info(f"  Created {len(created_ids)} section row(s) in Airtable.")
        return created_ids

    def get_done_sections_for_page(self, page_slug: str) -> list[dict]:
        """Fetch all 'done' Section rows for a given page_slug, sorted by Sort Order."""
        if not page_slug:
            slug_filter = "OR({Page Slug} = '', {Page Slug} = BLANK())"
        else:
            slug_filter = f"{{Page Slug}} = '{page_slug}'"

        params = {
            "filterByFormula": f"AND({{Status}} = 'done', {{Type}} = 'Section', {slug_filter})",
            "fields[]": FIELDS,
            "sort[0][field]": "Sort Order",
            "sort[0][direction]": "asc",
        }
        records = self._fetch_all(params)

        sections = []
        for record in records:
            fields = record.get("fields", {})
            component_name = fields.get("Component Name", "").strip()
            if not component_name:
                continue
            sections.append({
                "id": record["id"],
                "component_name": component_name,
                "sort_order": fields.get("Sort Order", 999),
            })

        sections.sort(key=lambda s: s.get("sort_order", 999))
        return sections

    def update_status(self, record_id: str, status: str) -> None:
        """Update Status field. Fails silently if field doesn't exist."""
        url = f"{self._base_url}/{record_id}"
        payload = {"fields": {"Status": status}}

        try:
            resp = requests.patch(url, headers=self.headers, json=payload)
            resp.raise_for_status()
            log.debug(f"  Airtable status → '{status}' for record {record_id}")
        except requests.exceptions.HTTPError:
            log.debug(f"  Could not update status to '{status}' for record {record_id}")

    # ── Internal ─────────────────────────────────────────────────────────────

    def _fetch_all(self, params: dict) -> list[dict]:
        """Fetch all records with pagination."""
        records = []
        offset = None

        while True:
            if offset:
                params["offset"] = offset

            resp = requests.get(self._base_url, headers=self.headers, params=params)
            resp.raise_for_status()

            data = resp.json()
            records.extend(data.get("records", []))
            offset = data.get("offset")
            if not offset:
                break

        return records

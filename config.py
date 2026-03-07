"""
config.py — Load and validate environment variables from .env
"""

import os
from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(__file__), ".env"))

REQUIRED_KEYS = [
    "AIRTABLE_TOKEN",
    "AIRTABLE_BASE_ID",
    "AIRTABLE_TABLE_NAME",
    "FIGMA_TOKEN",
    "PROJECT_DIR",
    "GITHUB_BRANCH",
]

OPTIONAL_KEYS = [
    "CLAUDE_ENABLED",     # true/false to enable Claude CLI processing
    "CLAUDE_MODEL",       # e.g., claude-sonnet-4-5-20250514 (supports thinking)
    "CONCURRENCY_LIMIT",  # max parallel Claude processes (default: 5)
    "BRAND_NAME",         # company/brand name for branding context
]


def load_config() -> dict:
    config = {key: os.getenv(key) for key in REQUIRED_KEYS}
    missing = [k for k, v in config.items() if not v]
    if missing:
        raise EnvironmentError(f"Missing required env vars: {', '.join(missing)}")

    # Load optional keys (None if not set)
    for key in OPTIONAL_KEYS:
        config[key] = os.getenv(key)

    return config

# Figma → Code Automation Pipeline

Automatically converts Figma screens → React/TypeScript components using Claude Code,
tracked via Notion and auto-pushed to GitHub.

---

## Architecture

```
Notion DB (pending screens)
    ↓
Figma API (fetch sections/frames per screen)
    ↓
Prompt Builder (1 prompt per section, mobile-aware)
    ↓
Claude Code CLI / API (generates component per section)
    ↓
GitHub (auto commit + push)
    ↓
Notion DB (status → done)
```

---

## Notion Database Setup

Create a Notion database with these exact columns:

| Column Name   | Type    | Notes                                         |
|---------------|---------|-----------------------------------------------|
| Name          | Title   | Screen name e.g. "Home Page"                  |
| Desktop URL   | URL     | Figma frame URL for desktop                   |
| Mobile URL    | URL     | Figma frame URL for mobile (optional)         |
| Status        | Select  | Options: pending, processing, done, failed, skipped |

---

## Setup

```bash
# 1. Clone this repo alongside your project
git clone <this-repo>
cd figma-to-code

# 2. Install dependencies
pip install -r requirements.txt

# 3. Copy and fill env
cp .env.example .env
# Edit .env with your tokens

# 4. Make sure your project has .claude/rules/ defined
ls /path/to/your/project/.claude/rules/

# 5. Run
python main.py
```

---

## How Claude Code is Invoked

The pipeline prefers **Claude Code CLI** (`claude` binary):

```bash
claude --print --dangerously-skip-permissions --allowedTools "Bash(git:false)"
```

- `--print` — non-interactive mode (for automation)
- `--dangerously-skip-permissions` — auto-approve all actions (CI-safe)
- `--allowedTools "Bash(git:false)"` — allows bash in CWD, blocks git (we handle git)

If Claude Code CLI is not installed, it falls back to the **Anthropic Python SDK** which calls the API directly and writes files programmatically.

---

## Mobile Handling

| Desktop URL | Mobile URL | Behavior                                  |
|-------------|------------|-------------------------------------------|
| ✅          | ✅         | Both layouts passed to Claude             |
| ✅          | ❌         | Claude makes it responsive automatically  |
| ❌          | ✅         | Screen skipped (desktop required)         |

---

## Running Automatically (cron)

```bash
# Run every 30 minutes
*/30 * * * * cd /path/to/figma-to-code && python main.py >> cron.log 2>&1
```

---

## File Structure

```
figma-to-code/
├── main.py              # Orchestrator
├── config.py            # Env loader
├── notion_client.py     # Notion DB API
├── figma_client.py      # Figma REST API
├── prompt_builder.py    # Per-section prompt generator
├── claude_runner.py     # Claude Code CLI / API runner
├── github_pusher.py     # Git commit + push
├── .env.example         # Env template
├── requirements.txt
└── pipeline.log         # Auto-generated logs
```
# figma-to-code

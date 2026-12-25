#!/usr/bin/env python3
"""Sync tech stack, GitHub telemetry, and featured projects SVGs from GitHub."""

from __future__ import annotations

import html
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

USERNAME = "1AbidD"
# Add tools that cannot be auto-detected from public GitHub repos (kept empty by default).
MANUAL_EXTRA: list[str] = []

ROOT = Path(__file__).resolve().parent.parent
ASSETS_DIR = ROOT / "assets"
README_PATH = ROOT / "README.md"

# Harmonized Deep Cosmos / Interstellar palette (amber primary, ice-blue secondary, muted celestial tones).
LANG_COLORS: dict[str, str] = {
    "Python": "#f59e0b",
    "Dart": "#7dd3fc",
    "C++": "#a78bfa",
    "CMake": "#94a3b8",
    "HTML": "#fcd34d",
    "CSS": "#38bdf8",
    "JavaScript": "#fbbf24",
    "TypeScript": "#60a5fa",
    "Kotlin": "#c084fc",
    "Swift": "#f87171",
    "Dockerfile": "#38bdf8",
    "C": "#cbd5e1",
    "Jupyter Notebook": "#fb923c",
    "SQL": "#34d399",
}

PY_DEP_PATTERNS: list[tuple[str, str]] = [
    (r"\bflask\b", "Flask"),
    (r"\bfastapi\b", "FastAPI"),
    (r"\bdjango\b", "Django"),
    (r"\bpandas\b", "Pandas"),
    (r"\bnumpy\b", "NumPy"),
    (r"\bscikit-learn\b|\bsklearn\b", "Scikit-learn"),
    (r"\btorch\b|\bpytorch\b", "PyTorch"),
    (r"\btensorflow\b", "TensorFlow"),
    (r"\bgradio\b", "Gradio"),
    (r"\bpydantic\b", "Pydantic"),
    (r"\bhuggingface[_-]hub\b", "Hugging Face"),
    (r"\bstreamlit\b", "Streamlit"),
    (r"\bsqlalchemy\b", "SQLAlchemy"),
    (r"\bjupyter\b|\bipykernel\b", "Jupyter"),
]

NODE_DEP_MAP: dict[str, str] = {
    "react": "React",
    "next": "Next.js",
    "vue": "Vue",
    "typescript": "TypeScript",
    "tailwindcss": "Tailwind CSS",
    "express": "Express",
    "vite": "Vite",
}

WEAK_DESCRIPTIONS = {
    "tugas kuliah di upload disini",
    "a new flutter project.",
    "a new flutter project",
}

# Flutter generates platform runner C++/CMake boilerplate that is not user-authored tooling.
GENERATED_RUNNER_PREFIXES = (
    "linux/",
    "windows/",
    "macos/",
    "ios/",
    "android/",
    "web/",
    "apps/linux/",
    "apps/windows/",
    "apps/macos/",
    "apps/ios/",
    "apps/android/",
    "apps/web/",
)


def _headers(accept: str = "application/vnd.github+json") -> dict[str, str]:
    headers = {"User-Agent": "1AbidD-profile-sync", "Accept": accept}
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def api_get_json(url: str) -> Any:
    req = urllib.request.Request(url, headers=_headers())
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_raw_text(owner: str, repo: str, branch: str, path: str) -> str | None:
    quoted = urllib.parse.quote(path, safe="/")
    url = f"https://raw.githubusercontent.com/{owner}/{repo}/{branch}/{quoted}"
    req = urllib.request.Request(url, headers={"User-Agent": "1AbidD-profile-sync"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.read().decode("utf-8", errors="replace")
    except (urllib.error.URLError, TimeoutError):
        return None


def fetch_non_fork_repos() -> list[dict[str, Any]]:
    url = f"https://api.github.com/users/{USERNAME}/repos?per_page=100&type=owner&sort=pushed"
    repos = api_get_json(url)
    # Exclude forks and the special profile repository itself so automation scripts do not skew stats.
    return [
        r
        for r in repos
        if not r.get("fork") and r.get("name", "").lower() != USERNAME.lower()
    ]


def fetch_user_telemetry(repos: list[dict[str, Any]]) -> dict[str, Any]:
    """Fetch real GitHub profile telemetry (repos, stars, followers, 1-year contributions)."""
    total_stars = sum(int(r.get("stargazers_count", 0)) for r in repos)
    followers: int | None = None
    contributions_year: int | None = None

    try:
        user = api_get_json(f"https://api.github.com/users/{USERNAME}")
        followers = int(user.get("followers", 0))
    except (urllib.error.URLError, TimeoutError, ValueError, KeyError):
        pass

    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if token:
        query = """
        query($login: String!) {
          user(login: $login) {
            contributionsCollection {
              contributionCalendar {
                totalContributions
              }
            }
          }
        }
        """
        payload = json.dumps({"query": query, "variables": {"login": USERNAME}}).encode("utf-8")
        req = urllib.request.Request(
            "https://api.github.com/graphql",
            data=payload,
            headers={**_headers("application/json"), "Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            contributions_year = int(
                data["data"]["user"]["contributionsCollection"]["contributionCalendar"]["totalContributions"]
            )
        except (urllib.error.URLError, TimeoutError, KeyError, TypeError, ValueError, json.JSONDecodeError):
            pass

    if contributions_year is None:
        # Fallback for local runs without GITHUB_TOKEN using the public contributions page.
        req = urllib.request.Request(
            f"https://github.com/users/{USERNAME}/contributions",
            headers={"User-Agent": "1AbidD-profile-sync"},
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                page = resp.read().decode("utf-8", errors="replace")
            m = re.search(r"([\d,]+)\s+contributions?\s+in the last year", page)
            if m:
                contributions_year = int(m.group(1).replace(",", ""))
        except (urllib.error.URLError, TimeoutError, ValueError):
            pass

    return {
        "public_repos": len(repos),
        "total_stars": total_stars,
        "followers": followers,
        "contributions_year": contributions_year,
    }


def collect_stack(repos: list[dict[str, Any]]) -> tuple[list[tuple[str, int, float]], list[str]]:
    lang_totals: dict[str, int] = {}
    detected_tools: list[str] = []

    def add_tool(name: str) -> None:
        if all(existing.lower() != name.lower() for existing in detected_tools):
            detected_tools.append(name)

    for repo in repos:
        name = repo["name"]
        branch = repo.get("default_branch") or "main"

        langs = api_get_json(f"https://api.github.com/repos/{USERNAME}/{name}/languages")
        for lang, size in langs.items():
            lang_totals[lang] = lang_totals.get(lang, 0) + int(size)

        try:
            tree_data = api_get_json(
                f"https://api.github.com/repos/{USERNAME}/{name}/git/trees/{branch}?recursive=1"
            )
            paths = [
                item["path"]
                for item in tree_data.get("tree", [])
                if item.get("type") == "blob"
            ]
        except (urllib.error.URLError, TimeoutError):
            paths = []

        checked_requirements: set[str] = set()
        for path in paths:
            lower = path.lower()
            base = lower.split("/")[-1]
            is_runner = lower.startswith(GENERATED_RUNNER_PREFIXES)

            if base == "pubspec.yaml":
                content = fetch_raw_text(USERNAME, name, branch, path) or ""
                if re.search(r"^\s*flutter\s*:", content, re.M):
                    add_tool("Flutter")
                add_tool("Dart")
                if re.search(r"firebase_core|cloud_firestore|firebase_auth", content):
                    add_tool("Firebase")
                if re.search(r"\bsqflite\b", content):
                    add_tool("SQLite")

            elif base in ("requirements.txt", "pyproject.toml"):
                if path not in checked_requirements:
                    checked_requirements.add(path)
                    content = (fetch_raw_text(USERNAME, name, branch, path) or "").lower()
                    add_tool("Python")
                    for pattern, label in PY_DEP_PATTERNS:
                        if re.search(pattern, content):
                            add_tool(label)

            elif base in ("dockerfile", "docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml"):
                add_tool("Docker")

            elif base == "package.json" and not is_runner:
                raw_pkg = fetch_raw_text(USERNAME, name, branch, path)
                add_tool("Node.js")
                if raw_pkg:
                    try:
                        pkg = json.loads(raw_pkg)
                        deps = {**pkg.get("dependencies", {}), **pkg.get("devDependencies", {})}
                        for dep_key, label in NODE_DEP_MAP.items():
                            if dep_key in deps:
                                add_tool(label)
                    except json.JSONDecodeError:
                        pass

            elif base.endswith((".cpp", ".cc", ".cxx")) and not is_runner:
                add_tool("C++")

            elif base == "cmakelists.txt" and not is_runner:
                add_tool("CMake")

            elif base.endswith(".ipynb"):
                add_tool("Jupyter")

            elif base.endswith(".sql"):
                add_tool("SQL")

            elif base.endswith(".html") and not is_runner:
                add_tool("HTML")

            elif base in ("database.py", "db.py"):
                content = fetch_raw_text(USERNAME, name, branch, path) or ""
                if "sqlite3" in content:
                    add_tool("SQLite")

        primary_lang = repo.get("language")
        if primary_lang in ("Python", "Dart", "C++", "JavaScript", "TypeScript"):
            add_tool(primary_lang)

    for manual_item in MANUAL_EXTRA:
        if manual_item.strip():
            add_tool(manual_item.strip())

    total_bytes = sum(lang_totals.values()) or 1
    ranked_langs = sorted(lang_totals.items(), key=lambda kv: kv[1], reverse=True)
    lang_rows = [
        (lang, size, (size / total_bytes) * 100.0)
        for lang, size in ranked_langs
        if (size / total_bytes) * 100.0 >= 0.3
    ][:6]

    return lang_rows, detected_tools


def fetch_featured_projects(fallback_repos: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], str]:
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if token:
        query = """
        query($login: String!) {
          user(login: $login) {
            pinnedItems(first: 6, types: REPOSITORY) {
              nodes {
                ... on Repository {
                  name
                  description
                  url
                  stargazerCount
                  pushedAt
                  isFork
                  primaryLanguage {
                    name
                    color
                  }
                }
              }
            }
          }
        }
        """
        payload = json.dumps({"query": query, "variables": {"login": USERNAME}}).encode("utf-8")
        req = urllib.request.Request(
            "https://api.github.com/graphql",
            data=payload,
            headers={**_headers("application/json"), "Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            nodes = (
                data.get("data", {})
                .get("user", {})
                .get("pinnedItems", {})
                .get("nodes", [])
            )
            pinned = [
                {
                    "name": n["name"],
                    "description": n.get("description"),
                    "url": n["url"],
                    "stars": int(n.get("stargazerCount", 0)),
                    "pushed_at": (n.get("pushedAt") or "")[:10],
                    "language": (n.get("primaryLanguage") or {}).get("name") or "Unknown",
                    "color": LANG_COLORS.get((n.get("primaryLanguage") or {}).get("name") or ""),
                }
                for n in nodes
                if n and not n.get("isFork")
            ]
            if pinned:
                return pinned[:4], "PINNED"
        except (urllib.error.URLError, TimeoutError, KeyError, json.JSONDecodeError):
            pass

    recent = sorted(fallback_repos, key=lambda r: r.get("pushed_at", ""), reverse=True)[:4]
    projects = [
        {
            "name": r["name"],
            "description": r.get("description"),
            "url": r["html_url"],
            "stars": int(r.get("stargazers_count", 0)),
            "pushed_at": (r.get("pushed_at") or "")[:10],
            "language": r.get("language") or "Unknown",
            "color": LANG_COLORS.get(r.get("language") or ""),
        }
        for r in recent
    ]
    return projects, "RECENT"


def clean_description(desc: str | None) -> str | None:
    if not desc:
        return None
    text = " ".join(desc.strip().split())
    if len(text) < 6 or text.lower() in WEAK_DESCRIPTIONS:
        return None
    return text


def truncate(text: str, max_len: int) -> str:
    return text if len(text) <= max_len else text[: max_len - 3].rstrip() + "..."


def render_tech_stack_svg(
    lang_rows: list[tuple[str, int, float]],
    tools: list[str],
    telemetry: dict[str, Any],
) -> str:
    """Render Interstellar Observatory telemetry, language spectrum, and detected tooling SVG."""
    # Top telemetry metric columns (only real GitHub values; omit unavailable metrics cleanly).
    metrics: list[tuple[str, str, str]] = [
        ("PUBLIC REPOS", str(telemetry["public_repos"]), "#f8fafc"),
        ("DETECTED TOOLS", str(len(tools)), "#7dd3fc"),
    ]
    if telemetry.get("contributions_year") is not None:
        metrics.append(("12M CONTRIBUTIONS", f'{telemetry["contributions_year"]:,}', "#fbbf24"))
    if telemetry.get("total_stars", 0) > 0:
        metrics.append(("TOTAL STARS", str(telemetry["total_stars"]), "#fde68a"))
    elif telemetry.get("followers") is not None:
        metrics.append(("FOLLOWERS", str(telemetry["followers"]), "#e2e8f0"))

    col_w = 816 / max(1, len(metrics))
    metrics_svg: list[str] = []
    for idx, (label, val, val_color) in enumerate(metrics):
        x = 32 + idx * col_w
        if idx > 0:
            metrics_svg.append(
                f'    <line x1="{x:.1f}" y1="62" x2="{x:.1f}" y2="108" stroke="#1c2538" stroke-width="1"/>'
            )
        pad_x = x + (18 if idx > 0 else 0)
        metrics_svg.append(
            f'    <text x="{pad_x:.1f}" y="74" font-family="ui-monospace, \'SFMono-Regular\', Menlo, Consolas, monospace" '
            f'font-size="10" fill="#94a3b8" letter-spacing="1.2">{html.escape(label)}</text>\n'
            f'    <text x="{pad_x:.1f}" y="102" font-family="\'Segoe UI\', system-ui, -apple-system, sans-serif" '
            f'font-size="24" font-weight="700" fill="{val_color}">{html.escape(val)}</text>'
        )

    # Segmented horizontal spectrum bar across full 816px width (gap-accurate, never clips).
    spectrum_y = 148
    spectrum_w = 816.0
    gap_w = 1.5
    usable_w = spectrum_w - gap_w * max(0, len(lang_rows) - 1)
    total_pct = sum(pct for _, _, pct in lang_rows) or 100.0
    raw_widths = [max(5.0, (pct / total_pct) * usable_w) for _, _, pct in lang_rows]
    scale = usable_w / sum(raw_widths) if raw_widths else 1.0
    seg_x = 32.0
    spectrum_svg: list[str] = []
    for idx, ((lang, _size, _pct), rw) in enumerate(zip(lang_rows, raw_widths)):
        color = LANG_COLORS.get(lang, "#f59e0b")
        w = rw * scale
        spectrum_svg.append(
            f'    <rect x="{seg_x:.1f}" y="{spectrum_y}" width="{w:.1f}" height="8" fill="{color}"/>'
        )
        seg_x += w + gap_w

    # Two-column language precision breakdown with generous label room.
    lang_start_y = 182
    lang_row_h = 30
    lang_rows_svg: list[str] = []
    for idx, (lang, _size, pct) in enumerate(lang_rows):
        col = idx % 2
        row = idx // 2
        x = 32 if col == 0 else 452
        y = lang_start_y + row * lang_row_h
        color = LANG_COLORS.get(lang, "#f59e0b")
        bar_w = 166.0
        fill_w = max(4.0, (pct / 100.0) * bar_w)
        lang_rows_svg.append(
            f'    <circle cx="{x + 5}" cy="{y - 4}" r="3.5" fill="{color}"/>\n'
            f'    <text x="{x + 17}" y="{y}" font-family="ui-monospace, \'SFMono-Regular\', Menlo, Consolas, monospace" '
            f'font-size="12" font-weight="600" fill="#e2e8f0">{html.escape(lang)}</text>\n'
            f'    <rect x="{x + 158}" y="{y - 8}" width="{bar_w:.0f}" height="6" rx="3" fill="#111d35"/>\n'
            f'    <rect x="{x + 158}" y="{y - 8}" width="{fill_w:.1f}" height="6" rx="3" fill="{color}"/>\n'
            f'    <text x="{x + 392}" y="{y}" text-anchor="end" font-family="ui-monospace, \'SFMono-Regular\', Menlo, Consolas, monospace" '
            f'font-size="11.5" fill="#94a3b8">{pct:.1f}%</text>'
        )

    if not lang_rows:
        lang_rows_svg.append(
            f'    <text x="32" y="{lang_start_y}" font-family="ui-monospace, \'SFMono-Regular\', Menlo, Consolas, monospace" '
            f'font-size="12" fill="#94a3b8">No public repository languages detected yet.</text>'
        )

    lang_grid_rows = max(1, (len(lang_rows) + 1) // 2)
    tools_header_y = lang_start_y + lang_grid_rows * lang_row_h + 16
    chips_svg: list[str] = []
    cursor_x = 32.0
    cursor_y = tools_header_y + 18
    max_x = 848.0

    for tool in tools:
        chip_w = max(56.0, len(tool) * 7.1 + 20.0)
        if cursor_x + chip_w > max_x:
            cursor_x = 32.0
            cursor_y += 32
        chips_svg.append(
            f'    <rect x="{cursor_x:.1f}" y="{cursor_y}" width="{chip_w:.1f}" height="24" rx="6" fill="#0d1424" stroke="#1e293b" stroke-width="1"/>\n'
            f'    <text x="{cursor_x + chip_w / 2:.1f}" y="{cursor_y + 16}" text-anchor="middle" '
            f'font-family="ui-monospace, \'SFMono-Regular\', Menlo, Consolas, monospace" font-size="11" fill="#cbd5e1">{html.escape(tool)}</text>'
        )
        cursor_x += chip_w + 7.0

    height = int(cursor_y + 48)
    synced = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 880 {height}" width="880" height="{height}" role="img" aria-label="Auto-synced GitHub telemetry and tech stack for 1AbidD">
  <defs>
    <linearGradient id="tsBg" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#05070c"/>
      <stop offset="100%" stop-color="#0b101b"/>
    </linearGradient>
    <clipPath id="spectrumClip">
      <rect x="32" y="{spectrum_y}" width="{spectrum_w:.0f}" height="8" rx="4"/>
    </clipPath>
  </defs>

  <rect x="0.5" y="0.5" width="879" height="{height - 1}" rx="12" fill="url(#tsBg)" stroke="#1c2538" stroke-width="1.2"/>

  <!-- Subtle top-right observatory arc motif -->
  <circle cx="848" cy="18" r="68" fill="none" stroke="#1c2538" stroke-width="0.7" stroke-dasharray="3 6" opacity="0.65"/>

  <g font-family="ui-monospace, 'SFMono-Regular', Menlo, Consolas, monospace">
    <polygon points="36,24 40,28 36,32 32,28" fill="#f59e0b"/>
    <text x="50" y="32" font-size="11.5" font-weight="700" fill="#f8fafc" letter-spacing="1.4">TELEMETRY // STACK &amp; ACTIVITY</text>
    <text x="848" y="32" text-anchor="end" font-size="10.5" fill="#94a3b8">AUTO-SYNC {synced}</text>
    <line x1="32" y1="46" x2="848" y2="46" stroke="#1c2538" stroke-width="1"/>
  </g>

  <g>
{chr(10).join(metrics_svg)}
  </g>

  <line x1="32" y1="122" x2="848" y2="122" stroke="#1c2538" stroke-width="1"/>
  <text x="32" y="139" font-family="ui-monospace, 'SFMono-Regular', Menlo, Consolas, monospace" font-size="10" font-weight="600" fill="#94a3b8" letter-spacing="1.2">LANGUAGE SPECTRUM (NON-FORK PUBLIC REPOS)</text>

  <rect x="32" y="{spectrum_y}" width="{spectrum_w:.0f}" height="8" rx="4" fill="#111d35"/>
  <g clip-path="url(#spectrumClip)">
{chr(10).join(spectrum_svg)}
  </g>

  <g>
{chr(10).join(lang_rows_svg)}
  </g>

  <g font-family="ui-monospace, 'SFMono-Regular', Menlo, Consolas, monospace">
    <line x1="32" y1="{tools_header_y - 14}" x2="848" y2="{tools_header_y - 14}" stroke="#1c2538" stroke-width="1"/>
    <text x="32" y="{tools_header_y + 4}" font-size="10" font-weight="600" fill="#94a3b8" letter-spacing="1.2">DETECTED FRAMEWORKS &amp; TOOLING</text>
  </g>

  <g>
{chr(10).join(chips_svg)}
  </g>
</svg>
"""


def render_projects_svg(projects: list[dict[str, Any]], source_tag: str) -> str:
    """Render an editorial Mission Log: lead spotlight repo + compact hairline manifest rows."""
    elements: list[str] = []
    y = 62

    for idx, proj in enumerate(projects):
        name = html.escape(truncate(proj["name"], 52))
        desc = clean_description(proj.get("description"))
        lang = proj.get("language") or "Unknown"
        dot_color = proj.get("color") or LANG_COLORS.get(lang, "#f59e0b")
        stars = proj.get("stars", 0)
        pushed = proj.get("pushed_at", "")
        meta_bits = []
        if stars > 0:
            meta_bits.append(f"★ {stars}")
        if pushed:
            meta_bits.append(f"UPDATED {pushed}")
        meta_right = "  ·  ".join(meta_bits)

        if idx == 0:
            # Lead featured repository gets prominent asymmetric spotlight treatment (R-14).
            box_h = 84 if desc else 64
            desc_el = ""
            if desc:
                desc_el = (
                    f'    <text x="52" y="{y + 56}" font-family="\'Segoe UI\', system-ui, -apple-system, sans-serif" '
                    f'font-size="13" fill="#cbd5e1">{html.escape(truncate(desc, 84))}</text>\n'
                )
            elements.append(
                f'  <g>\n'
                f'    <rect x="32" y="{y}" width="816" height="{box_h}" rx="8" fill="#0b1222" stroke="#243149" stroke-width="1"/>\n'
                f'    <rect x="32" y="{y + 12}" width="3" height="{box_h - 24}" rx="1.5" fill="#f59e0b"/>\n'
                f'    <text x="52" y="{y + 30}" font-family="ui-monospace, \'SFMono-Regular\', Menlo, Consolas, monospace" '
                f'font-size="15.5" font-weight="700" fill="#f8fafc">{name}</text>\n'
                f'{desc_el}'
                f'    <circle cx="834" cy="{y + 25}" r="4" fill="{dot_color}"/>\n'
                f'    <text x="822" y="{y + 29}" text-anchor="end" font-family="ui-monospace, \'SFMono-Regular\', Menlo, Consolas, monospace" '
                f'font-size="11.5" font-weight="600" fill="#e2e8f0">{html.escape(lang)}</text>\n'
                f'    <text x="834" y="{y + (56 if desc else 48)}" text-anchor="end" font-family="ui-monospace, \'SFMono-Regular\', Menlo, Consolas, monospace" '
                f'font-size="10.5" fill="#94a3b8">{html.escape(meta_right)}</text>\n'
                f'  </g>'
            )
            y += box_h + 18
        else:
            # Supporting repositories sit in clean horizontal manifest rows without awkward blank gaps.
            row_h = 62 if desc else 44
            if idx > 1:
                elements.append(f'  <line x1="32" y1="{y}" x2="848" y2="{y}" stroke="#1c2538" stroke-width="1"/>')
            desc_el = ""
            if desc:
                desc_el = (
                    f'    <text x="56" y="{y + 46}" font-family="\'Segoe UI\', system-ui, -apple-system, sans-serif" '
                    f'font-size="12" fill="#94a3b8">{html.escape(truncate(desc, 78))}</text>\n'
                )
            num = f"0{idx + 1}"
            elements.append(
                f'  <g>\n'
                f'    <text x="32" y="{y + 26}" font-family="ui-monospace, \'SFMono-Regular\', Menlo, Consolas, monospace" '
                f'font-size="10.5" fill="#94a3b8">{num}</text>\n'
                f'    <text x="56" y="{y + 26}" font-family="ui-monospace, \'SFMono-Regular\', Menlo, Consolas, monospace" '
                f'font-size="13.5" font-weight="600" fill="#f8fafc">{name}</text>\n'
                f'{desc_el}'
                f'    <circle cx="672" cy="{y + 22}" r="3.5" fill="{dot_color}"/>\n'
                f'    <text x="683" y="{y + 26}" font-family="ui-monospace, \'SFMono-Regular\', Menlo, Consolas, monospace" '
                f'font-size="11.5" fill="#cbd5e1">{html.escape(lang)}</text>\n'
                f'    <text x="848" y="{y + 26}" text-anchor="end" font-family="ui-monospace, \'SFMono-Regular\', Menlo, Consolas, monospace" '
                f'font-size="10.5" fill="#94a3b8">{html.escape(meta_right)}</text>\n'
                f'  </g>'
            )
            y += row_h

    if not projects:
        elements.append(
            f'  <text x="32" y="{y + 24}" font-family="ui-monospace, \'SFMono-Regular\', Menlo, Consolas, monospace" '
            f'font-size="12" fill="#94a3b8">No public repositories available yet.</text>'
        )
        y += 44

    height = y + 20
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 880 {height}" width="880" height="{height}" role="img" aria-label="Featured GitHub projects for 1AbidD">
  <defs>
    <linearGradient id="prBg" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#05070c"/>
      <stop offset="100%" stop-color="#0b101b"/>
    </linearGradient>
  </defs>

  <rect x="0.5" y="0.5" width="879" height="{height - 1}" rx="12" fill="url(#prBg)" stroke="#1c2538" stroke-width="1.2"/>

  <g font-family="ui-monospace, 'SFMono-Regular', Menlo, Consolas, monospace">
    <polygon points="36,24 40,28 36,32 32,28" fill="#f59e0b"/>
    <text x="50" y="32" font-size="11.5" font-weight="700" fill="#f8fafc" letter-spacing="1.4">MISSION LOG // FEATURED REPOSITORIES</text>
    <text x="848" y="32" text-anchor="end" font-size="10.5" fill="#94a3b8">SOURCE: {html.escape(source_tag)}</text>
    <line x1="32" y1="46" x2="848" y2="46" stroke="#1c2538" stroke-width="1"/>
  </g>

{chr(10).join(elements)}
</svg>
"""


def build_project_links_markdown(projects: list[dict[str, Any]]) -> str:
    links = [
        f'<a href="{p["url"]}">{html.escape(p["name"])}</a>'
        for p in projects
    ]
    return '<p align="center">\n  ' + " &nbsp;&middot;&nbsp; ".join(links) + "\n</p>"


def replace_marker_block(text: str, marker: str, replacement: str) -> str:
    start = f"<!-- {marker}:START -->"
    end = f"<!-- {marker}:END -->"
    pattern = re.compile(rf"({re.escape(start)})(.*?)({re.escape(end)})", re.S)
    if not pattern.search(text):
        return text
    return pattern.sub(rf"\1\n{replacement}\n\3", text, count=1)


def main() -> None:
    repos = fetch_non_fork_repos()
    telemetry = fetch_user_telemetry(repos)
    lang_rows, tools = collect_stack(repos)
    projects, source_tag = fetch_featured_projects(repos)

    ASSETS_DIR.mkdir(parents=True, exist_ok=True)

    tech_svg = render_tech_stack_svg(lang_rows, tools, telemetry)
    tech_path = ASSETS_DIR / "tech-stack.svg"
    tech_path.write_text(tech_svg, encoding="utf-8")

    proj_svg = render_projects_svg(projects, source_tag)
    proj_path = ASSETS_DIR / "projects.svg"
    proj_path.write_text(proj_svg, encoding="utf-8")

    if README_PATH.is_file():
        readme = README_PATH.read_text(encoding="utf-8")
        updated = replace_marker_block(readme, "PROJECTS_LINKS", build_project_links_markdown(projects))
        if updated != readme:
            README_PATH.write_text(updated, encoding="utf-8")

    print(f"Telemetry: {telemetry}")
    print(f"Detected languages: {[r[0] for r in lang_rows]}")
    print(f"Detected tools: {tools}")
    print(f"Featured projects ({source_tag}): {[p['name'] for p in projects]}")
    print(f"Wrote {tech_path} ({len(tech_svg.encode('utf-8'))} bytes)")
    print(f"Wrote {proj_path} ({len(proj_svg.encode('utf-8'))} bytes)")


if __name__ == "__main__":
    main()

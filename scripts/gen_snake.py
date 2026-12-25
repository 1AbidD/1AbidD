#!/usr/bin/env python3
"""Generate an animated Interstellar-themed GitHub contribution snake SVG.

Unlike Platane/snk, pathfinding is strictly constrained inside the contribution
calendar grid [0..W-1] x [0..6] so the snake never leaves the grid border.
"""

from __future__ import annotations

import argparse
import heapq
import html
import json
import os
import re
import urllib.error
import urllib.request
from collections import deque
from datetime import date
from pathlib import Path
from typing import Any

DEFAULT_USERNAME = "1AbidD"
GRID_ROWS = 7
SNAKE_LEN = 4
DIRS = ((1, 0), (0, 1), (-1, 0), (0, -1))

LEVEL_MAP = {
    "NONE": 0,
    "FIRST_QUARTILE": 1,
    "SECOND_QUARTILE": 2,
    "THIRD_QUARTILE": 3,
    "FOURTH_QUARTILE": 4,
}


def fetch_contributions_graphql(username: str, token: str) -> tuple[list[list[int]], int]:
    """Fetch exact contribution calendar matrix [col][row] via GitHub GraphQL API."""
    query = """
    query($login: String!) {
      user(login: $login) {
        contributionsCollection {
          contributionCalendar {
            totalContributions
            weeks {
              contributionDays {
                weekday
                contributionLevel
              }
            }
          }
        }
      }
    }
    """
    payload = json.dumps({"query": query, "variables": {"login": username}}).encode("utf-8")
    req = urllib.request.Request(
        "https://api.github.com/graphql",
        data=payload,
        headers={
            "User-Agent": "1AbidD-profile-snake",
            "Accept": "application/json",
            "Content-Type": "application/json",
            "Authorization": f"Bearer {token}",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        data = json.loads(resp.read().decode("utf-8"))

    cal = data["data"]["user"]["contributionsCollection"]["contributionCalendar"]
    weeks = cal["weeks"]
    grid: list[list[int]] = []
    for week in weeks:
        col = [0] * GRID_ROWS
        for day in week.get("contributionDays", []):
            wd = int(day["weekday"])
            if 0 <= wd < GRID_ROWS:
                col[wd] = LEVEL_MAP.get(day.get("contributionLevel", "NONE"), 0)
        grid.append(col)
    return grid, int(cal.get("totalContributions", 0))


def fetch_contributions_public(username: str) -> tuple[list[list[int]], int]:
    """Fallback fetcher using GitHub's public contributions calendar fragment."""
    req = urllib.request.Request(
        f"https://github.com/users/{username}/contributions",
        headers={"User-Agent": "1AbidD-profile-snake"},
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        page = resp.read().decode("utf-8", errors="replace")

    tags = re.findall(r"<td[^>]*ContributionCalendar-day[^>]*>", page)
    entries: list[tuple[date, int]] = []
    for tag in tags:
        dm = re.search(r'data-date="(\d{4}-\d{2}-\d{2})"', tag)
        lm = re.search(r'data-level="(\d)"', tag)
        if dm and lm:
            entries.append((date.fromisoformat(dm.group(1)), max(0, min(4, int(lm.group(1))))))

    if not entries:
        raise RuntimeError(f"No contribution cells parsed from public page for '{username}'")

    entries.sort(key=lambda item: item[0])
    # Align column 0 to the Sunday of the earliest date so rows always map 0=Sun..6=Sat.
    first_date = entries[0][0]
    first_sunday_ord = first_date.toordinal() - ((first_date.weekday() + 1) % 7)
    last_sunday_ord = entries[-1][0].toordinal() - ((entries[-1][0].weekday() + 1) % 7)
    num_weeks = (last_sunday_ord - first_sunday_ord) // 7 + 1

    grid = [[0] * GRID_ROWS for _ in range(num_weeks)]
    for d, level in entries:
        col = (d.toordinal() - first_sunday_ord) // 7
        row = (d.weekday() + 1) % 7
        if 0 <= col < num_weeks and 0 <= row < GRID_ROWS:
            grid[col][row] = level

    m_total = re.search(r"([\d,]+)\s+contributions?\s+in the last year", page)
    total = int(m_total.group(1).replace(",", "")) if m_total else sum(
        1 for col in grid for lvl in col if lvl > 0
    )
    return grid, total


def fetch_contributions(username: str) -> tuple[list[list[int]], int]:
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if token:
        try:
            return fetch_contributions_graphql(username, token)
        except (urllib.error.URLError, TimeoutError, KeyError, TypeError, json.JSONDecodeError):
            pass
    return fetch_contributions_public(username)


def _in_bounds(x: int, y: int, width: int, height: int = GRID_ROWS) -> bool:
    return 0 <= x < width and 0 <= y < height


def _reachable_space(
    start: tuple[int, int],
    blocked: set[tuple[int, int]],
    target: tuple[int, int],
    width: int,
    limit: int = 24,
) -> tuple[bool, int]:
    """Check if tail target is reachable or enough open cells remain inside the grid."""
    q = deque([start])
    seen = {start}
    found_target = False
    while q and len(seen) < limit:
        cx, cy = q.popleft()
        for dx, dy in DIRS:
            nx, ny = cx + dx, cy + dy
            if not _in_bounds(nx, ny, width):
                continue
            pos = (nx, ny)
            if pos == target:
                found_target = True
                return True, len(seen)
            if pos in blocked or pos in seen:
                continue
            seen.add(pos)
            q.append(pos)
    return found_target, len(seen)


def _is_safe_next_state(cand: tuple[tuple[int, int], ...], width: int) -> bool:
    head = cand[0]
    tail = cand[-1]
    blocked = set(cand[:-1])
    found_tail, open_cells = _reachable_space(head, blocked, tail, width, limit=18)
    return found_tail or open_cells >= 14


def _find_smooth_path(
    snake: tuple[tuple[int, int], ...],
    targets: set[tuple[int, int]],
    width: int,
    avoid_higher: set[tuple[int, int]],
    prefer_dir: tuple[int, int] | None,
) -> list[tuple[int, int]] | None:
    """Turn-minimizing Dijkstra strictly inside [0..width-1] x [0..6]."""
    head = snake[0]
    # Body segments excluding tail are blocked on the first step.
    blocked = set(snake[:-1])

    start_dir = prefer_dir if prefer_dir is not None else (0, 1)
    # Priority queue entries: (cost, steps, x, y, dx, dy)
    pq: list[tuple[int, int, int, int, int, int]] = [(0, 0, head[0], head[1], start_dir[0], start_dir[1])]
    best_cost: dict[tuple[int, int, int, int], int] = {(head[0], head[1], start_dir[0], start_dir[1]): 0}
    parent: dict[tuple[int, int, int, int], tuple[int, int, int, int] | None] = {
        (head[0], head[1], start_dir[0], start_dir[1]): None
    }

    while pq:
        cost, steps, cx, cy, pdx, pdy = heapq.heappop(pq)
        state = (cx, cy, pdx, pdy)
        if cost > best_cost.get(state, 10**9):
            continue

        if steps > 0 and (cx, cy) in targets:
            # Reconstruct cell path excluding current head.
            path: list[tuple[int, int]] = []
            cur: tuple[int, int, int, int] | None = state
            while cur is not None:
                path.append((cur[0], cur[1]))
                cur = parent[cur]
            path.reverse()
            return path[1:]

        for dx, dy in DIRS:
            nx, ny = cx + dx, cy + dy
            if not _in_bounds(nx, ny, width):
                continue
            npos = (nx, ny)
            # Only block static body cells within the first SNAKE_LEN steps; after that the tail clears them.
            if steps < SNAKE_LEN - 1 and npos in blocked:
                continue
            turn_pen = 0 if (dx, dy) == (pdx, pdy) else 1
            higher_pen = 4 if npos in avoid_higher else 0
            ncost = cost + 10 + turn_pen + higher_pen
            nstate = (nx, ny, dx, dy)
            if ncost < best_cost.get(nstate, 10**9):
                best_cost[nstate] = ncost
                parent[nstate] = state
                heapq.heappush(pq, (ncost, steps + 1, nx, ny, dx, dy))

    return None


def _pick_safe_escape(
    snake: tuple[tuple[int, int], ...],
    width: int,
    goal: tuple[int, int],
) -> tuple[int, int]:
    """Fallback single in-bounds step maximizing safety and progress toward goal."""
    head = snake[0]
    blocked = set(snake[:-1])
    best: tuple[tuple[int, int, int], tuple[int, int]] | None = None

    for dx, dy in DIRS:
        nx, ny = head[0] + dx, head[1] + dy
        if not _in_bounds(nx, ny, width):
            continue
        npos = (nx, ny)
        if npos in blocked:
            continue
        cand = (npos,) + snake[:-1]
        found_tail, open_cells = _reachable_space(npos, set(cand[:-1]), cand[-1], width, limit=24)
        dist = abs(nx - goal[0]) + abs(ny - goal[1])
        score = (1 if found_tail else 0, open_cells, -dist)
        if best is None or score > best[0]:
            best = (score, npos)

    if best is None:
        raise RuntimeError(f"Snake trapped with no legal in-bounds move from {snake}")
    return best[1]


def solve_snake_path(grid: list[list[int]]) -> tuple[list[tuple[int, int]], dict[tuple[int, int], int]]:
    """Compute a seamless, strictly in-bounds snake path visiting every active cell.

    Returns:
      - full_chain: sequence of cell coordinates [(x, y), ...] of length (SNAKE_LEN + total_moves)
        where at tick t (0 <= t <= total_moves), segment k is at full_chain[t + SNAKE_LEN - 1 - k].
      - eaten_at: mapping {(x, y): tick} when each active cell (level > 0) is eaten.
    """
    width = len(grid)
    if width < 2:
        raise ValueError("Contribution grid must have at least 2 columns")

    # Initial 4-segment snake along column 0, strictly inside [0..W-1] x [0..6].
    init_tail_to_head = [(0, 0), (0, 1), (0, 2), (0, 3)]
    snake: tuple[tuple[int, int], ...] = tuple(reversed(init_tail_to_head))
    full_chain: list[tuple[int, int]] = list(init_tail_to_head)

    remaining: dict[tuple[int, int], int] = {
        (x, y): grid[x][y]
        for x in range(width)
        for y in range(GRID_ROWS)
        if grid[x][y] > 0
    }
    eaten_at: dict[tuple[int, int], int] = {}
    tick = 0
    last_dir: tuple[int, int] = (0, 1)

    if snake[0] in remaining:
        eaten_at[snake[0]] = 0
        del remaining[snake[0]]

    def step_to(npos: tuple[int, int]) -> None:
        nonlocal snake, tick, last_dir
        hx, hy = snake[0]
        assert _in_bounds(npos[0], npos[1], width), f"Out-of-bounds move: {npos}"
        assert abs(npos[0] - hx) + abs(npos[1] - hy) == 1, f"Non-adjacent move: {snake[0]} -> {npos}"
        assert npos not in snake[:-1], f"Self-collision move: {npos} in {snake}"
        last_dir = (npos[0] - hx, npos[1] - hy)
        snake = (npos,) + snake[:-1]
        full_chain.append(npos)
        tick += 1
        if npos in remaining:
            eaten_at[npos] = tick
            del remaining[npos]

    # If the user has zero contributions in the last year, patrol smoothly inside the grid.
    patrol_waypoints = [(width - 1, 3), (width - 1, 1), (1, 1)] if not remaining else []

    max_steps = width * GRID_ROWS * 12

    # Phase 1: Eat all active cells in ascending level order (1 -> 2 -> 3 -> 4).
    while remaining and tick < max_steps:
        cur_level = min(remaining.values())
        targets = {pos for pos, lvl in remaining.items() if lvl == cur_level}
        higher = {pos for pos, lvl in remaining.items() if lvl > cur_level}

        path = _find_smooth_path(snake, targets, width, higher, last_dir)
        if not path:
            nearest = min(targets, key=lambda p: abs(p[0] - snake[0][0]) + abs(p[1] - snake[0][1]))
            step_to(_pick_safe_escape(snake, width, nearest))
            continue

        # Follow the planned path while every step stays safe and strictly in bounds.
        for nxt in path:
            if nxt in snake[:-1]:
                break
            cand = (nxt,) + snake[:-1]
            if not _is_safe_next_state(cand, width):
                step_to(_pick_safe_escape(snake, width, path[-1]))
                break
            step_to(nxt)
            if not remaining or nxt in targets:
                break

    # Optional calm patrol if there were zero contributions.
    for wp in patrol_waypoints:
        while snake[0] != wp and tick < max_steps:
            path = _find_smooth_path(snake, {wp}, width, set(), last_dir)
            if not path:
                step_to(_pick_safe_escape(snake, width, wp))
                continue
            for nxt in path:
                if nxt in snake[:-1] or not _is_safe_next_state((nxt,) + snake[:-1], width):
                    step_to(_pick_safe_escape(snake, width, wp))
                    break
                step_to(nxt)

    # Phase 2: Seamless in-bounds return to exact starting posture [(0,3),(0,2),(0,1),(0,0)].
    # Route to entry point (1, 0), then walk (0, 0) -> (0, 1) -> (0, 2) -> (0, 3).
    return_dock = [(1, 0), (0, 0), (0, 1), (0, 2), (0, 3)]
    for idx_wp, wp in enumerate(return_dock):
        # Avoid stepping onto upcoming dock cells prematurely when approaching (1, 0).
        avoid = set(return_dock[1:]) if idx_wp == 0 else set()
        guard = 0
        while snake[0] != wp and guard < width * GRID_ROWS * 2:
            guard += 1
            path = _find_smooth_path(snake, {wp}, width, avoid, last_dir)
            if path:
                nxt = path[0]
                if nxt not in snake[:-1] and (idx_wp > 0 or _is_safe_next_state((nxt,) + snake[:-1], width)):
                    step_to(nxt)
                    continue
            step_to(_pick_safe_escape(snake, width, wp))

    # Hard verification of all pathfinding invariants before emitting SVG.
    assert not remaining, f"Unvisited active cells remain: {len(remaining)}"
    assert snake == tuple(reversed(init_tail_to_head)), f"Loop did not return cleanly: {snake}"
    for i, (cx, cy) in enumerate(full_chain):
        assert _in_bounds(cx, cy, width), f"Out-of-bounds cell at index {i}: {(cx, cy)}"
        if i > 0:
            px, py = full_chain[i - 1]
            assert abs(cx - px) + abs(cy - py) == 1, f"Discontinuous jump at index {i}"
    total_moves = len(full_chain) - SNAKE_LEN
    for t in range(total_moves + 1):
        segs = [full_chain[t + SNAKE_LEN - 1 - k] for k in range(SNAKE_LEN)]
        assert len(set(segs)) == SNAKE_LEN, f"Self-overlap at tick {t}: {segs}"

    return full_chain, eaten_at


def _compress_keyframes(positions: list[tuple[int, int]]) -> list[tuple[int, tuple[int, int]]]:
    """Keep only start, end, and direction-change vertices for compact linear CSS interpolation."""
    n = len(positions)
    if n <= 2:
        return [(i, positions[i]) for i in range(n)]
    out: list[tuple[int, tuple[int, int]]] = [(0, positions[0])]
    for i in range(1, n - 1):
        prev_d = (positions[i][0] - positions[i - 1][0], positions[i][1] - positions[i - 1][1])
        next_d = (positions[i + 1][0] - positions[i][0], positions[i + 1][1] - positions[i][1])
        if prev_d != next_d:
            out.append((i, positions[i]))
    out.append((n - 1, positions[-1]))
    return out


def render_snake_svg(
    grid: list[list[int]],
    full_chain: list[tuple[int, int]],
    eaten_at: dict[tuple[int, int], int],
    total_contributions: int,
    username: str,
) -> str:
    """Render strictly in-bounds Interstellar Observatory contribution snake SVG."""
    width_cols = len(grid)
    cell_size = 12
    gap = 3
    pitch = cell_size + gap  # 15px per column/row

    grid_w = width_cols * pitch - gap
    grid_h = GRID_ROWS * pitch - gap
    svg_w = 880
    svg_h = 224
    origin_x = (svg_w - grid_w) / 2.0
    origin_y = 62.0

    total_moves = max(1, len(full_chain) - SNAKE_LEN)
    # Comfortable constant speed: ~95ms per cell step, clamped to [10s, 36s].
    duration_ms = max(10000, min(36000, total_moves * 95))

    def pct(tick_val: float) -> str:
        return f"{max(0.0, min(100.0, (tick_val / total_moves) * 100.0)):.3f}%"

    css_rules: list[str] = []

    # Active cell fade-out animations at the exact tick the snake head reaches them.
    cell_rects: list[str] = []
    eaten_by_level: dict[int, list[int]] = {1: [], 2: [], 3: [], 4: []}
    anim_idx = 0

    for x in range(width_cols):
        for y in range(GRID_ROWS):
            lvl = grid[x][y]
            rx = origin_x + x * pitch
            ry = origin_y + y * pitch
            if lvl > 0 and (x, y) in eaten_at:
                t_eat = eaten_at[(x, y)]
                eaten_by_level[lvl].append(t_eat)
                cls = f"e{anim_idx}"
                anim_idx += 1
                if t_eat == 0:
                    css_rules.append(
                        f"@keyframes {cls}{{0%,99.4%{{fill:var(--c0)}}100%{{fill:var(--c{lvl})}}}}"
                        f".c.{cls}{{fill:var(--c{lvl});animation-name:{cls}}}"
                    )
                else:
                    p_before = pct(max(0.0, t_eat - 0.15))
                    p_after = pct(min(total_moves, t_eat + 0.15))
                    css_rules.append(
                        f"@keyframes {cls}{{0%,{p_before}{{fill:var(--c{lvl})}}{p_after},99.4%{{fill:var(--c0)}}100%{{fill:var(--c{lvl})}}}}"
                        f".c.{cls}{{fill:var(--c{lvl});animation-name:{cls}}}"
                    )
                cell_rects.append(
                    f'    <rect class="c {cls}" x="{rx:.1f}" y="{ry:.1f}" width="{cell_size}" height="{cell_size}" rx="2.5"/>'
                )
            else:
                cell_rects.append(
                    f'    <rect class="c" x="{rx:.1f}" y="{ry:.1f}" width="{cell_size}" height="{cell_size}" rx="2.5"/>'
                )

    # Snake segment animations (head + 3 tapering segments), all strictly inside [0..W-1]x[0..6].
    seg_specs = [
        (12.0, 3.5, "#fde68a", "#f59e0b", 0.9),
        (10.4, 3.2, "#f59e0b", "none", 0.0),
        (8.8, 2.8, "#d97706", "none", 0.0),
        (7.2, 2.4, "#b45309", "none", 0.0),
    ]
    snake_els: list[str] = []
    for k, (size, rad, fill_col, stroke_col, stroke_w) in enumerate(seg_specs):
        offset = (cell_size - size) / 2.0
        seg_positions = [full_chain[t + SNAKE_LEN - 1 - k] for t in range(total_moves + 1)]
        keyframes = _compress_keyframes(seg_positions)
        kf_parts = []
        for t_idx, (gx, gy) in keyframes:
            px = origin_x + gx * pitch + offset
            py = origin_y + gy * pitch + offset
            kf_parts.append(f"{pct(t_idx)}{{transform:translate({px:.1f}px,{py:.1f}px)}}")
        css_rules.append(f"@keyframes s{k}{{{''.join(kf_parts)}}}.s.s{k}{{animation-name:s{k}}}")

        start_px = origin_x + seg_positions[0][0] * pitch + offset
        start_py = origin_y + seg_positions[0][1] * pitch + offset
        stroke_attr = f' stroke="{stroke_col}" stroke-width="{stroke_w}"' if stroke_w > 0 else ""
        snake_els.append(
            f'    <rect class="s s{k}" x="0" y="0" width="{size:.1f}" height="{size:.1f}" rx="{rad:.1f}" '
            f'fill="{fill_col}"{stroke_attr} style="transform:translate({start_px:.1f}px,{start_py:.1f}px)"/>'
        )

    # Bottom synchronized consumption progress bar across levels 1..4.
    bar_x = 36.0
    bar_y = 194.0
    bar_total_w = 560.0
    total_active = sum(len(v) for v in eaten_by_level.values())
    progress_els: list[str] = []

    if total_active > 0:
        cur_x = bar_x
        for lvl in (1, 2, 3, 4):
            ticks = sorted(eaten_by_level[lvl])
            if not ticks:
                continue
            seg_w = (len(ticks) / total_active) * bar_total_w
            kf_u = ["0%{transform:scaleX(0)}"]
            for idx_t, t_val in enumerate(ticks):
                prev_frac = idx_t / len(ticks)
                next_frac = (idx_t + 1) / len(ticks)
                p_prev = pct(max(0.0, t_val - 0.15))
                p_next = pct(min(total_moves, t_val + 0.15))
                kf_u.append(f"{p_prev}{{transform:scaleX({prev_frac:.4f})}}")
                kf_u.append(f"{p_next}{{transform:scaleX({next_frac:.4f})}}")
            kf_u.append("99.4%{transform:scaleX(1)}100%{transform:scaleX(0)}")
            css_rules.append(
                f"@keyframes u{lvl}{{{''.join(kf_u)}}}"
                f".u.u{lvl}{{fill:var(--c{lvl});transform-origin:{cur_x:.1f}px {bar_y:.1f}px;animation-name:u{lvl}}}"
            )
            progress_els.append(
                f'    <rect class="u u{lvl}" x="{cur_x:.1f}" y="{bar_y:.1f}" width="{seg_w:.1f}" height="6"/>'
            )
            cur_x += seg_w

    frame_x = origin_x - 8
    frame_y = origin_y - 8
    frame_w = grid_w + 16
    frame_h = grid_h + 16

    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {svg_w} {svg_h}" width="{svg_w}" height="{svg_h}" role="img" aria-label="Strictly in-bounds contribution orbit snake for {html.escape(username)}">
  <defs>
    <linearGradient id="snkBg" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#05070c"/>
      <stop offset="100%" stop-color="#0b101b"/>
    </linearGradient>
    <clipPath id="progClip">
      <rect x="{bar_x:.1f}" y="{bar_y:.1f}" width="{bar_total_w:.1f}" height="6" rx="3"/>
    </clipPath>
    <clipPath id="gridBoundsClip">
      <rect x="{frame_x:.1f}" y="{frame_y:.1f}" width="{frame_w:.1f}" height="{frame_h:.1f}" rx="8"/>
    </clipPath>
  </defs>
  <style>
    :root {{
      --c0: #0d1526;
      --c1: #1d3a5f;
      --c2: #38bdf8;
      --c3: #d97706;
      --c4: #fde68a;
    }}
    .c {{
      shape-rendering: geometricPrecision;
      fill: var(--c0);
      stroke: #172236;
      stroke-width: 0.7;
      animation: none {duration_ms}ms linear infinite;
    }}
    .s {{
      shape-rendering: geometricPrecision;
      animation: none {duration_ms}ms linear infinite;
    }}
    .u {{
      transform: scaleX(0);
      animation: none {duration_ms}ms linear infinite;
    }}
    {"".join(css_rules)}
    @media (prefers-reduced-motion: reduce) {{
      .c, .s, .u {{ animation: none !important; }}
      .u {{ transform: scaleX(1); }}
    }}
  </style>

  <rect x="0.5" y="0.5" width="{svg_w - 1}" height="{svg_h - 1}" rx="12" fill="url(#snkBg)" stroke="#1c2538" stroke-width="1.2"/>

  <g font-family="ui-monospace, 'SFMono-Regular', Menlo, Consolas, monospace">
    <polygon points="36,24 40,28 36,32 32,28" fill="#f59e0b"/>
    <text x="50" y="32" font-size="11.5" font-weight="700" fill="#f8fafc" letter-spacing="1.4">CONTRIBUTION ORBIT // {html.escape(username.upper())}</text>
    <text x="844" y="32" text-anchor="end" font-size="10.5" fill="#94a3b8">{total_contributions:,} CONTRIBUTIONS (12M)</text>
    <line x1="32" y1="44" x2="848" y2="44" stroke="#1c2538" stroke-width="1"/>
  </g>

  <!-- Crisp inner calendar boundary box: snake stays 100% strictly inside -->
  <rect x="{frame_x:.1f}" y="{frame_y:.1f}" width="{frame_w:.1f}" height="{frame_h:.1f}" rx="8" fill="#04060b" stroke="#1c2538" stroke-width="1"/>

  <g clip-path="url(#gridBoundsClip)">
{chr(10).join(cell_rects)}
{chr(10).join(snake_els)}
  </g>

  <!-- Synchronized progress rail and starlight intensity legend -->
  <rect x="{bar_x:.1f}" y="{bar_y:.1f}" width="{bar_total_w:.1f}" height="6" rx="3" fill="#0e1629"/>
  <g clip-path="url(#progClip)">
{chr(10).join(progress_els)}
  </g>

  <g font-family="ui-monospace, 'SFMono-Regular', Menlo, Consolas, monospace" font-size="10" fill="#94a3b8">
    <text x="732" y="200" text-anchor="end">Less</text>
    <rect x="740" y="191" width="11" height="11" rx="2.5" fill="#0d1526" stroke="#172236" stroke-width="0.7"/>
    <rect x="755" y="191" width="11" height="11" rx="2.5" fill="#1d3a5f"/>
    <rect x="770" y="191" width="11" height="11" rx="2.5" fill="#38bdf8"/>
    <rect x="785" y="191" width="11" height="11" rx="2.5" fill="#d97706"/>
    <rect x="800" y="191" width="11" height="11" rx="2.5" fill="#fde68a"/>
    <text x="844" y="200" text-anchor="end">More</text>
  </g>
</svg>
"""


def run_self_tests() -> None:
    """Verify strict in-bounds pathfinding across edge cases (empty, corners, dense)."""
    # 1. Empty 53x7 grid
    empty = [[0] * GRID_ROWS for _ in range(53)]
    chain, eaten = solve_snake_path(empty)
    assert len(eaten) == 0 and len(chain) > SNAKE_LEN

    # 2. All four extreme corners active across levels 1..4
    corners = [[0] * GRID_ROWS for _ in range(53)]
    corners[0][0] = 1
    corners[52][0] = 2
    corners[0][6] = 3
    corners[52][6] = 4
    chain, eaten = solve_snake_path(corners)
    assert set(eaten.keys()) == {(0, 0), (52, 0), (0, 6), (52, 6)}

    # 3. Dense stress grid (checkerboard + clusters across all 4 levels)
    dense = [[((x * 3 + y * 5) % 5) if (x + y) % 2 == 0 else 0 for y in range(GRID_ROWS)] for x in range(53)]
    expected_active = {(x, y) for x in range(53) for y in range(GRID_ROWS) if dense[x][y] > 0}
    chain, eaten = solve_snake_path(dense)
    assert set(eaten.keys()) == expected_active
    svg = render_snake_svg(dense, chain, eaten, len(expected_active), "self-test")
    assert 'viewBox="0 0 880 224"' in svg
    assert "translate(-" not in svg
    print(f"Self-tests PASS: empty, 4-corners, dense ({len(expected_active)} active cells, {len(chain) - SNAKE_LEN} steps)")


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate strictly in-bounds contribution snake SVG.")
    parser.add_argument("--username", default=DEFAULT_USERNAME, help="GitHub username")
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("dist/github-snake-dark.svg"),
        help="Output SVG file path",
    )
    parser.add_argument("--self-test", action="store_true", help="Run pathfinding invariant tests and exit")
    args = parser.parse_args()

    if args.self_test:
        run_self_tests()
        return

    grid, total_contributions = fetch_contributions(args.username)
    full_chain, eaten_at = solve_snake_path(grid)
    svg = render_snake_svg(grid, full_chain, eaten_at, total_contributions, args.username)

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(svg, encoding="utf-8")
    print(
        f"Wrote {args.output} ({len(svg.encode('utf-8'))} bytes) "
        f"[{len(grid)}x{GRID_ROWS} grid, {len(eaten_at)} active days eaten in {len(full_chain) - SNAKE_LEN} in-bounds steps]"
    )


if __name__ == "__main__":
    main()

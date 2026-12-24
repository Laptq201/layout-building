#!/usr/bin/env python3
"""Quota-aware model router for scripts/agy_review.sh and scripts/agy_code.sh (stdlib only).

Usage: agy_route.py <review|code> [--usage-json FILE|-]
Reads the output of `agy usage --json` and prints the chosen model id on stdout.
A one-line reason goes to stderr.

Rules are tried in order; the first whose quota fraction clears its threshold wins:
  gem   = lowest remaining_fraction over the "Gemini*" groups (missing group -> 0)
  third = lowest remaining_fraction over the groups whose name contains "Claude" (missing -> 0)
Thresholds are overridable with AGY_ROUTE_MIN_GEM (0.30), AGY_ROUTE_MIN_THIRD (0.15),
AGY_ROUTE_MIN_LAST (0.05).

Use-it-or-lose-it: when a group's weekly bucket resets within AGY_ROUTE_SOON_H hours (default 24), the
leftover quota of that group is about to refresh anyway, so its main-tier threshold drops to
AGY_ROUTE_MIN_SOON (0.10). The 5-hour bucket still counts (the group fraction is the minimum over buckets).
AGY_ROUTE_NOW (ISO time) overrides the clock, for tests.

Exit: 0 routed, 2 bad usage or threshold env, 8 no rule holds, 9 usage JSON unreadable
or status != SUCCESS.
"""

import argparse
import json
import os
import sys
from datetime import datetime, timezone

RULES = {
    "review": [
        ("gem", "AGY_ROUTE_MIN_GEM", 0.30, "gemini-4-neon-high"),
        ("third", "AGY_ROUTE_MIN_THIRD", 0.15, "claude-sonnet-5-5-high"),
        ("gem", "AGY_ROUTE_MIN_LAST", 0.05, "gemini-4-neon-low"),
    ],
    "code": [
        ("gem", "AGY_ROUTE_MIN_GEM", 0.30, "gemini-4-carbon-medium"),
        ("third", "AGY_ROUTE_MIN_THIRD", 0.15, "claude-sonnet-5-5-medium"),
        ("gem", "AGY_ROUTE_MIN_LAST", 0.05, "gemini-4-carbon-low"),
    ],
}
LABEL = {"gem": "gemini", "third": "claude"}


def die(code, msg):
    print("agy-route: " + msg, file=sys.stderr)
    sys.exit(code)


def group_min(groups, wanted):
    """Lowest remaining_fraction over the buckets of matching groups; 0 if no group matches."""
    values = []
    for g in groups:
        if not isinstance(g, dict) or not isinstance(g.get("name"), str):
            die(9, "malformed usage JSON: group without a name")
        if not wanted(g["name"]):
            continue
        buckets = g.get("buckets", [])
        if not isinstance(buckets, list):
            die(9, "malformed usage JSON: buckets is not a list")
        for b in buckets:
            frac = b.get("remaining_fraction") if isinstance(b, dict) else None
            if isinstance(frac, bool) or not isinstance(frac, (int, float)):
                die(9, "malformed usage JSON: bucket without numeric remaining_fraction")
            values.append(float(frac))
    return min(values) if values else 0.0


def now_utc():
    raw = os.environ.get("AGY_ROUTE_NOW")
    if raw:
        t = parse_time(raw)
        if t is None:
            die(2, f"AGY_ROUTE_NOW must be an ISO time, got {raw!r}")
        return t
    return datetime.now(timezone.utc)


def parse_time(text):
    if not isinstance(text, str) or not text:
        return None
    try:
        t = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def weekly_reset_hours(groups, wanted, now):
    """Hours until the earliest future weekly reset over matching groups; None if unknown."""
    hours = []
    for g in groups:
        if not isinstance(g, dict) or not isinstance(g.get("name"), str) or not wanted(g["name"]):
            continue
        for b in g.get("buckets", []) if isinstance(g.get("buckets"), list) else []:
            if not isinstance(b, dict) or b.get("window") != "weekly":
                continue
            t = parse_time(b.get("reset_time"))
            if t is not None and t > now:
                hours.append((t - now).total_seconds() / 3600)
    return min(hours) if hours else None


def threshold(name, default):
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return default
    try:
        return float(raw)
    except ValueError:
        die(2, f"{name} must be a number, got {raw!r}")


def load_usage(path):
    try:
        text = sys.stdin.read() if path == "-" else open(path, encoding="utf-8").read()
    except OSError as e:
        die(9, f"cannot read usage JSON: {e}")
    try:
        obj = json.loads(text)
    except json.JSONDecodeError as e:
        die(9, f"usage JSON is not valid JSON: {e}")
    if not isinstance(obj, dict) or obj.get("status") != "SUCCESS":
        die(9, f"usage status is not SUCCESS: {obj.get('status') if isinstance(obj, dict) else obj!r}")
    try:
        groups = obj["command"]["data"]["groups"]
    except (KeyError, TypeError):
        die(9, "malformed usage JSON: missing command.data.groups")
    if not isinstance(groups, list):
        die(9, "malformed usage JSON: groups is not a list")
    return groups


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("role", choices=sorted(RULES))
    parser.add_argument("--usage-json", default="-", help="file with `agy usage --json` output, or - for stdin")
    args = parser.parse_args(argv)

    groups = load_usage(args.usage_json)
    gem = group_min(groups, lambda n: n.startswith("Gemini"))
    third = group_min(groups, lambda n: "Claude" in n)
    fractions = {"gem": gem, "third": third}

    now = now_utc()
    soon_h = threshold("AGY_ROUTE_SOON_H", 24.0)
    min_soon = threshold("AGY_ROUTE_MIN_SOON", 0.10)
    resets = {"gem": weekly_reset_hours(groups, lambda n: n.startswith("Gemini"), now),
              "third": weekly_reset_hours(groups, lambda n: "Claude" in n, now)}

    chosen, reason = None, None
    for key, env_name, default, model in RULES[args.role]:
        limit = threshold(env_name, default)
        note = ""
        if env_name != "AGY_ROUTE_MIN_LAST" and resets[key] is not None and resets[key] <= soon_h:
            if min_soon < limit:
                limit = min_soon
                note = f", weekly reset in {resets[key]:.0f}h"
        if fractions[key] >= limit:
            chosen = model
            reason = f"{LABEL[key]}>={limit * 100:.0f}%{note}"
            break

    summary = (f"agy-route: role={args.role} gemini={gem * 100:.0f}% claude={third * 100:.0f}% -> "
               f"{chosen or 'none'}")
    if chosen is None:
        print(summary + " (no tier has enough quota)", file=sys.stderr)
        sys.exit(8)
    print(summary + f" ({reason})", file=sys.stderr)
    print(chosen)
    return 0


if __name__ == "__main__":
    sys.exit(main())

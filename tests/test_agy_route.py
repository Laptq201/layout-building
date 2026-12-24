"""Unit tests for scripts/agy_route.py (stdlib router, no agy calls)."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROUTE = Path(__file__).resolve().parents[1] / "scripts" / "agy_route.py"


def usage(gem=None, third=None, status="SUCCESS", groups=None):
    """Build `agy usage --json` output. gem/third: list of remaining fractions, None = group absent."""
    if groups is None:
        groups = []
        if gem is not None:
            groups.append({"name": "Gemini Models", "buckets": [
                {"id": f"gemini-{i}", "remaining_fraction": v} for i, v in enumerate(gem)]})
        if third is not None:
            groups.append({"name": "Claude and GPT models", "buckets": [
                {"id": f"3p-{i}", "remaining_fraction": v} for i, v in enumerate(third)]})
    return {"status": status, "command": {"name": "usage", "data": {"groups": groups}}}


def route(role, doc=None, raw=None, env=None):
    text = raw if raw is not None else json.dumps(doc)
    full_env = {k: v for k, v in os.environ.items() if not k.startswith("AGY_ROUTE_")}
    full_env.update(env or {})
    return subprocess.run([sys.executable, str(ROUTE), role, "--usage-json", "-"],
                          input=text, capture_output=True, text=True, env=full_env, timeout=30)


@pytest.mark.parametrize("role, gem, third, model", [
    ("review", [0.91], [1.0], "gemini-4-neon-high"),
    ("review", [0.19], [1.0], "claude-sonnet-5-5-high"),
    ("review", [0.10], [0.10], "gemini-4-neon-low"),
    ("code", [0.91], [1.0], "gemini-4-carbon-medium"),
    ("code", [0.19], [1.0], "claude-sonnet-5-5-medium"),
    ("code", [0.10], [0.10], "gemini-4-carbon-low"),
])
def test_each_rule_branch(role, gem, third, model):
    res = route(role, usage(gem=gem, third=third))
    assert res.returncode == 0, res.stderr
    assert res.stdout == model + "\n"
    assert f"role={role}" in res.stderr and "->" in res.stderr


def test_stdout_is_only_the_model_and_stderr_has_reason():
    res = route("review", usage(gem=[0.19], third=[1.0]))
    assert res.stdout == "claude-sonnet-5-5-high\n"
    assert "agy-route: role=review gemini=19% claude=100% -> claude-sonnet-5-5-high (claude>=15%)" in res.stderr


def test_thresholds_are_inclusive():
    assert route("review", usage(gem=[0.30], third=[0.0])).stdout == "gemini-4-neon-high\n"
    assert route("review", usage(gem=[0.29], third=[0.15])).stdout == "claude-sonnet-5-5-high\n"
    assert route("review", usage(gem=[0.05], third=[0.0])).stdout == "gemini-4-neon-low\n"


def test_min_over_buckets_is_used():
    # The weekly bucket is the bottleneck even though the 5h bucket is full.
    res = route("review", usage(gem=[0.91, 0.10], third=[1.0]))
    assert res.stdout == "claude-sonnet-5-5-high\n"


def test_missing_claude_group_counts_as_zero():
    assert route("review", usage(gem=[0.50], third=None)).stdout == "gemini-4-neon-high\n"
    res = route("review", usage(gem=[0.10], third=None))
    assert res.stdout == "gemini-4-neon-low\n"


def test_missing_gemini_group_counts_as_zero():
    res = route("code", usage(gem=None, third=[1.0]))
    assert res.stdout == "claude-sonnet-5-5-medium\n"


def test_no_rule_holds_exits_8():
    res = route("review", usage(gem=[0.04], third=[0.10]))
    assert res.returncode == 8
    assert res.stdout == ""
    assert "no tier has enough quota" in res.stderr


def test_threshold_env_overrides():
    env = {"AGY_ROUTE_MIN_GEM": "0.5"}
    assert route("review", usage(gem=[0.4], third=[0.9]), env=env).stdout == "claude-sonnet-5-5-high\n"
    env = {"AGY_ROUTE_MIN_GEM": "0.5", "AGY_ROUTE_MIN_THIRD": "0.95", "AGY_ROUTE_MIN_LAST": "0.01"}
    assert route("review", usage(gem=[0.4], third=[0.9]), env=env).stdout == "gemini-4-neon-low\n"


def test_bad_threshold_env_is_usage_error():
    res = route("review", usage(gem=[0.9], third=[1.0]), env={"AGY_ROUTE_MIN_GEM": "lots"})
    assert res.returncode == 2


@pytest.mark.parametrize("raw", ["not json", "", "[1, 2"])
def test_bad_json_exits_9(raw):
    res = route("review", raw=raw)
    assert res.returncode == 9
    assert res.stdout == ""


def test_status_not_success_exits_9():
    res = route("review", usage(gem=[0.9], third=[1.0], status="FAILED"))
    assert res.returncode == 9


def test_missing_groups_key_exits_9():
    res = route("review", raw=json.dumps({"status": "SUCCESS", "command": {"data": {}}}))
    assert res.returncode == 9


def test_bucket_without_fraction_exits_9():
    doc = usage(groups=[{"name": "Gemini Models", "buckets": [{"id": "x"}]}])
    res = route("review", doc)
    assert res.returncode == 9


def test_usage_json_from_file(tmp_path):
    f = tmp_path / "usage.json"
    f.write_text(json.dumps(usage(gem=[0.91], third=[1.0])))
    res = subprocess.run([sys.executable, str(ROUTE), "code", "--usage-json", str(f)],
                         capture_output=True, text=True, timeout=30)
    assert res.stdout == "gemini-4-carbon-medium\n"


def usage_with_reset(gem, gem_reset, third, third_reset):
    return {"status": "SUCCESS", "command": {"name": "usage", "data": {"groups": [
        {"name": "Gemini Models", "buckets": [
            {"id": "g-w", "window": "weekly", "remaining_fraction": gem, "reset_time": gem_reset},
            {"id": "g-5", "window": "5h", "remaining_fraction": 1.0, "reset_time": "2026-12-19T10:30:05Z"}]},
        {"name": "Claude and GPT models", "buckets": [
            {"id": "t-w", "window": "weekly", "remaining_fraction": third, "reset_time": third_reset},
            {"id": "t-5", "window": "5h", "remaining_fraction": 1.0, "reset_time": ""}]},
    ]}}}


NOW = {"AGY_ROUTE_NOW": "2026-12-19T05:00:00Z"}


def test_gemini_resetting_soon_is_spent_first():
    # today's numbers: gemini 23% resets in ~14 h, claude 16% resets in 4 days
    doc = usage_with_reset(0.23, "2026-12-19T19:18:58Z", 0.16, "2026-12-23T14:05:12Z")
    res = route("code", doc, env=NOW)
    assert res.stdout == "gemini-4-carbon-medium\n", res.stderr
    assert "weekly reset in 14h" in res.stderr


def test_without_a_near_reset_the_old_threshold_holds():
    doc = usage_with_reset(0.23, "2026-12-25T19:18:58Z", 0.16, "2026-12-23T14:05:12Z")
    assert route("code", doc, env=NOW).stdout == "claude-sonnet-5-5-medium\n"


def test_soon_threshold_still_needs_some_quota_left():
    doc = usage_with_reset(0.06, "2026-12-19T19:18:58Z", 0.50, "2026-12-23T14:05:12Z")
    assert route("review", doc, env=NOW).stdout == "claude-sonnet-5-5-high\n"


def test_past_or_missing_reset_times_are_ignored():
    doc = usage_with_reset(0.23, "2026-12-01T00:00:00Z", 0.16, "")
    assert route("code", doc, env=NOW).stdout == "claude-sonnet-5-5-medium\n"


def test_soon_window_and_threshold_are_overridable():
    doc = usage_with_reset(0.23, "2026-12-19T19:18:58Z", 0.16, "2026-12-23T14:05:12Z")
    env = dict(NOW, AGY_ROUTE_SOON_H="6")
    assert route("code", doc, env=env).stdout == "claude-sonnet-5-5-medium\n"
    env = dict(NOW, AGY_ROUTE_MIN_SOON="0.30")
    assert route("code", doc, env=env).stdout == "claude-sonnet-5-5-medium\n"


def test_bad_now_is_rejected():
    res = route("code", usage(gem=[0.9], third=[0.9]), env={"AGY_ROUTE_NOW": "not a time"})
    assert res.returncode == 2

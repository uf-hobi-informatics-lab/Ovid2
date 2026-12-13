"""Pure pieces of :mod:`ovid2.profiles`: schema, YAML, env file, catalogue."""

from __future__ import annotations

import pytest

from ovid2.profiles import envfile, yamlio
from ovid2.profiles.diff import diff, flatten_leaves
from ovid2.profiles.runtime_catalogue import RUNTIME_FIELDS, flatten, from_env, nest, to_env
from ovid2.profiles.schema import validate_doc

pytestmark = pytest.mark.unit


def test_minimal_profile_is_valid() -> None:
    assert validate_doc({"ovid2_profile": 1}) == []


def test_unknown_keys_are_errors_at_every_level() -> None:
    doc = {
        "ovid2_profile": 1,
        "bogus": 1,
        "settings": {"ui": {"display_timezon": "UTC"}},
        "runtime": {"web": {"bindd": "x"}},
    }
    paths = {i.path for i in validate_doc(doc)}
    assert {"<root>", "settings.ui", "runtime.web"} <= paths


def test_annotation_keys_are_allowed() -> None:
    assert validate_doc({"ovid2_profile": 1, "x-note": "kept"}) == []


def test_wrong_version_and_bad_enum_are_rejected() -> None:
    assert validate_doc({"ovid2_profile": 2})
    assert validate_doc({"ovid2_profile": 1, "runtime": {"execution_mode": "magic"}})
    assert validate_doc({"ovid2_profile": 1, "install": {"deployment": "cloud"}})


def test_deployment_is_never_a_runtime_field() -> None:
    assert "OVID2_DEPLOYMENT" not in {f.env for f in RUNTIME_FIELDS}
    assert validate_doc({"ovid2_profile": 1, "runtime": {"deployment": "dev"}})


def test_runtime_flatten_nest_and_env_round_trip() -> None:
    runtime = {
        "web": {"bind": "127.0.0.1:9000", "max_parallel_jobs": 3},
        "execution_mode": "inprocess",
    }
    assert nest(flatten(runtime)) == runtime
    env = to_env(runtime)
    assert env == {
        "OVID2_WEB_BIND": "127.0.0.1:9000",
        "OVID2_WEB_MAX_PARALLEL_JOBS": "3",
        "OVID2_EXECUTION_MODE": "inprocess",
    }
    assert from_env(env) == runtime


def test_env_block_preserves_foreign_lines() -> None:
    existing = "OVID2_MCP_API_TOKEN=keep-me\n# a comment\n"
    first = envfile.merge_managed(existing, envfile.render_env({"web": {"bind": "127.0.0.1:1"}}))
    second = envfile.merge_managed(first, envfile.render_env({"web": {"bind": "127.0.0.1:2"}}))
    assert "OVID2_MCP_API_TOKEN=keep-me" in second
    assert "# a comment" in second
    assert second.count(envfile.BEGIN) == 1
    assert envfile.parse_env(second) == {"OVID2_WEB_BIND": "127.0.0.1:2"}
    assert "OVID2_MCP_API_TOKEN" not in envfile.parse_env(second)


def test_env_values_with_spaces_are_quoted_and_read_back() -> None:
    text = envfile.render_env({"paths": {"data_dir": "/srv/my data"}})
    assert 'OVID2_DATA_DIR="/srv/my data"' in text
    assert envfile.parse_env(text) == {"OVID2_DATA_DIR": "/srv/my data"}


def test_yaml_parse_reports_the_line() -> None:
    doc, issues = yamlio.parse("ovid2_profile: 1\nname: [oops\n")
    assert doc is None
    assert issues and issues[0].path.startswith("line ")
    assert yamlio.parse("- a\n")[0] is None


def test_yaml_dump_orders_keys_and_round_trips() -> None:
    doc = {"workspaces": {}, "name": "a", "ovid2_profile": 1, "settings": {}}
    text = yamlio.dump(doc)
    keys = [ln.split(":")[0] for ln in text.splitlines() if ln and not ln.startswith("#")]
    assert keys == ["ovid2_profile", "name", "settings", "workspaces"]
    assert yamlio.parse(text)[0] == doc


def test_patch_keeps_comments_when_ruamel_is_present() -> None:
    pytest.importorskip("ruamel.yaml")
    text = "ovid2_profile: 1\n# why this name\nname: a\n"
    new, lost = yamlio.patch(text, {"ovid2_profile": 1, "name": "b"})
    assert not lost
    assert "# why this name" in new and "name: b" in new


def test_flatten_leaves_treats_lists_as_values() -> None:
    assert flatten_leaves({"a": {"b": [1, 2]}, "c": 3}) == {"a.b": [1, 2], "c": 3}


def test_diff_merges_resources_and_runtime_but_never_removes_them() -> None:
    live = {
        "workspaces": {"default": {"engines": {"old": {"type": "duckdb", "args": {}}}}},
        "runtime": {"web": {"bind": "127.0.0.1:8090"}, "execution_mode": "container"},
    }
    target = {
        "workspaces": {"default": {"engines": {"new": {"type": "duckdb", "args": {}}}}},
        "runtime": {"web": {"bind": "127.0.0.1:9000"}},
    }
    changes = {(c.op, c.path) for c in diff(live, target)}
    assert changes == {
        ("add", "workspaces.default.engines.new"),
        ("change", "runtime.web.bind"),
    }


def test_diff_ignores_an_omitted_section() -> None:
    live = {"settings": {"ui": {"display_timezone": "UTC"}}, "packs": {"enabled": ["a"]}}
    assert diff(live, {"ovid2_profile": 1}) == []


def test_empty_args_and_missing_secret_ref_are_not_a_change() -> None:
    from ovid2.profiles.diff import diff

    live = {"workspaces": {"default": {"engines": {"duck": {"type": "duckdb", "args": {}}}}}}
    bare = {"workspaces": {"default": {"engines": {"duck": {"type": "duckdb"}}}}}
    nulled = {
        "workspaces": {
            "default": {"engines": {"duck": {"type": "duckdb", "args": {}, "secret_ref": None}}}
        }
    }
    assert diff(live, bare) == []
    assert diff(live, nulled) == []
    other = {"workspaces": {"default": {"engines": {"duck": {"type": "duckdb", "args": {"x": 1}}}}}}
    assert [c.op for c in diff(live, other)] == ["change"]


def test_the_manual_example_is_a_valid_profile() -> None:
    """The document shown in the manual must pass the schema it documents."""
    import re
    from pathlib import Path

    import yaml

    from ovid2.profiles.schema import validate_doc

    page = (
        Path(__file__).resolve().parents[3] / "src/ovid2/resources/manual/08-operations/profiles.md"
    )
    block = re.search(r"```yaml\n(ovid2_profile.*?)```", page.read_text("utf-8"), re.S)
    assert block is not None
    assert validate_doc(yaml.safe_load(block.group(1))) == []

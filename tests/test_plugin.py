import argparse
import importlib.metadata
import json
import pathlib
from unittest import mock

import pytest
from ansible.inventory.manager import InventoryManager
from ansible.parsing.dataloader import DataLoader

from kolla_ansible_plugin_playbooks import config
from kolla_ansible_plugin_playbooks import hooks
from kolla_ansible_plugin_playbooks import runner

Entry = config.Entry


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    monkeypatch.delenv(config.ENV_FILE, raising=False)
    monkeypatch.delenv(hooks.ENV_SKIP, raising=False)


def _write(tmp_path, text):
    f = tmp_path / "playbooks.yml"
    f.write_text(text)
    return str(f)


def _load(tmp_path, text):
    return config.load(_write(tmp_path, text), str(tmp_path))


def _names(entries):
    return [e.name for e in entries]


def _args(tmp_path, **kw):
    base = {
        "become": False,
        "check": False,
        "extra_vars": ["a=1"],
        "kolla_config_path": str(tmp_path),
        "limit": None,
        "list_tasks": False,
        "playbooks_file": None,
        "skip_playbooks": False,
        "skip_tags": "x",
        "tags": "core",
    }
    base.update(kw)
    return argparse.Namespace(**base)


def _failing_cmd():
    cmd = mock.Mock()
    cmd.run_playbooks.side_effect = [SystemExit(2), None]
    return cmd


def _hook():
    cmd = mock.Mock(cmd_name="deploy")
    return hooks.PostActionHook(cmd), cmd


def _run_hook(hook, args, return_code=0):
    hook.before(args)
    hook.after(args, return_code)


def _registry(tmp_path):
    (tmp_path / "a.yml").touch()
    _write(
        tmp_path,
        "playbooks:\n"
        "  - {name: a, path: a.yml, stages: [post-deploy]}\n"
        "  - {name: b, path: b.yml, stages: [post-upgrade]}\n",
    )


def test_parse_defaults(tmp_path):
    (e,) = _load(
        tmp_path,
        "playbooks:\n  - {name: a, path: a.yml, stages: post-deploy,"
        " tags: [x, y]}\n",
    )
    assert e.path == str(tmp_path / "a.yml")
    assert e.stages == ["post-deploy"]
    assert e.tags == "x,y"
    assert e.enabled is True and e.become is False


def test_parse_manual_stage_and_home_path(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", "/home/op")
    (e,) = _load(
        tmp_path, "playbooks:\n  - {name: a, path: ~/a.yml, stages: [x]}\n"
    )
    assert e.path == "/home/op/a.yml"
    assert e.stages == ["x"]


def test_parse_empty_tags(tmp_path):
    (e,) = _load(
        tmp_path, "playbooks:\n  - {name: a, path: a.yml, tags: []}\n"
    )
    assert e.tags is None


@pytest.mark.parametrize("text", ["", "playbooks:\n", "playbooks: []\n"])
def test_parse_empty(tmp_path, text):
    assert _load(tmp_path, text) == []


@pytest.mark.parametrize(
    "text,msg",
    [
        ("foo: 1\n", "top level"),
        ("playbooks: ''\n", "must be a list"),
        ("playbooks: 0\n", "must be a list"),
        ("playbooks: false\n", "must be a list"),
        ("playbooks: {name: a, path: a.yml}\n", "must be a list"),
        ("playbooks:\n  - {name: a}\n", "'path' is required"),
        ("playbooks:\n  - {name: off, path: a.yml}\n", "quote it"),
        (
            "playbooks:\n  - {name: a, path: a.yml}\n"
            "  - {name: a, path: a.yml}\n",
            "duplicate",
        ),
        ("playbooks:\n  - {name: a, path: a.yml, bogus: 1}\n", "unknown keys"),
        ("playbooks:\n  - {name: a, path: a.yml, enabled: 'no'}\n", "boolean"),
        (
            "playbooks:\n  - {name: a, path: a.yml, stages: post-deploys}\n",
            "unknown stage 'post-deploys'",
        ),
        (
            "playbooks:\n  - {name: a, path: a.yml,"
            " extra_vars: {when: 2026-12-01}}\n",
            "quote dates",
        ),
    ],
)
def test_parse_errors(tmp_path, text, msg):
    with pytest.raises(config.ConfigError, match=msg):
        _load(tmp_path, text)


def test_load_non_utf8(tmp_path):
    f = tmp_path / "playbooks.yml"
    f.write_bytes(b"playbooks:\n  - {name: caf\xe9, path: a.yml}\n")
    with pytest.raises(config.ConfigError, match="cannot parse"):
        config.load(str(f), str(tmp_path))


def test_load_example():
    example = pathlib.Path(__file__).parent.parent / "etc/kolla/playbooks.yml"
    entries = {e.name: e for e in config.load(str(example), "/etc/kolla")}
    assert list(entries) == sorted(entries)
    assert len(entries) == 6
    assert set(config.AUTO_STAGES) <= {
        s for e in entries.values() for s in e.stages
    }
    assert (
        entries["os-hardening"].path == "/etc/kolla/playbooks/os-hardening.yml"
    )
    assert entries["flavors-and-images"].stages == ["post-deploy"]
    assert entries["flavors-and-images"].tags == "flavors,images"
    assert entries["os-updates"].extra_vars == {"reboot": False}
    assert _names(config.select(entries.values(), stage="maintenance")) == [
        "os-updates"
    ]


def test_check_files(tmp_path):
    (tmp_path / "a.yml").touch()
    entries = _load(
        tmp_path,
        "playbooks:\n  - {name: a, path: a.yml}\n"
        "  - {name: gone, path: /nonexistent.yml, enabled: false}\n",
    )
    config.check_files(config.select(entries))
    with pytest.raises(config.ConfigError, match="not readable"):
        config.check_files(config.select(entries, names=["gone"]))


def test_check_stage():
    config.check_stage("maintenance")
    config.check_stage("post-upgrade")
    with pytest.raises(config.ConfigError, match="unknown stage"):
        config.check_stage("post-upgarde")


def test_check_stage_with_entries():
    entries = [Entry("a", "/a", enabled=False, stages=["maintenance"])]
    config.check_stage("maintenance", entries)
    config.check_stage("post-deploy", entries)
    with pytest.raises(config.ConfigError, match="no playbook lists"):
        config.check_stage("maintanance", entries)


def test_hooked_commands_have_entry_points():
    assert all(
        importlib.metadata.entry_points(group="kolla_ansible.cli." + c)
        for c in config.HOOKED_COMMANDS
    )


def test_resolve_file(monkeypatch):
    assert config.resolve_file("/etc/kolla") == (
        "/etc/kolla/playbooks.yml",
        False,
    )
    monkeypatch.setenv(config.ENV_FILE, "/env.yml")
    assert config.resolve_file("/etc/kolla") == ("/env.yml", True)
    assert config.resolve_file("/etc/kolla", "/cli.yml") == ("/cli.yml", True)


def test_select():
    entries = [
        Entry("a", "/a", stages=["post-deploy"]),
        Entry("b", "/b", stages=["post-upgrade"]),
        Entry("c", "/c", enabled=False, stages=["post-deploy"]),
    ]
    assert _names(config.select(entries)) == ["a", "b"]
    assert _names(config.select(entries, stage="post-deploy")) == ["a"]
    assert _names(config.select(entries, ["c", "a"])) == ["a", "c"]
    assert _names(config.select(entries, ["c"], "post-deploy")) == ["c"]
    with pytest.raises(config.ConfigError, match="unknown"):
        config.select(entries, ["zzz"])
    with pytest.raises(config.ConfigError, match=r"not in stage .*: b$"):
        config.select(entries, ["a", "b"], "post-deploy")


@pytest.mark.parametrize(
    "cli,entry,want",
    [
        (None, "compute", "compute"),
        ("compute01", None, "compute01"),
        ("compute01", "compute", "compute01,&compute"),
        ("compute01,compute02", "compute", "compute01,compute02,&compute"),
        ("a:b", "compute", "a,b,&compute"),
        ("compute01", "compute,!c3", "compute01,&compute,!c3"),
        ("!c3", "compute,storage", "!c3,compute,storage"),
        ("c1,c2", "compute,!c2", "c1,c2,&compute,!c2"),
        ("@retry", "compute", "@retry,&compute"),
    ],
)
def test_combine_limits(cli, entry, want):
    assert runner.combine_limits(cli, entry) == want


@pytest.mark.parametrize("cli,entry", [("a,b", "c,d"), ("@retry", "a,b")])
def test_combine_limits_error(cli, entry):
    with pytest.raises(runner.LimitError):
        runner.combine_limits(cli, entry)


@pytest.mark.parametrize(
    "cli,entry",
    [
        ("c1", "compute"),
        ("c1,s1", "compute"),
        ("c1,c2,s1", "compute,!c2"),
        ("!c3", "compute,storage"),
        ("compute,storage", "!c3,!s2"),
        ("k1,c1", "control"),
        ("all", "storage"),
        ("compute", "&storage"),
        ("compute:!c1", "c1:c2"),
    ],
)
def test_combine_limits_matches_ansible(tmp_path, cli, entry):
    ini = tmp_path / "inventory.ini"
    ini.write_text("[compute]\nc1\nc2\nc3\n[storage]\ns1\ns2\n[control]\nk1\n")
    inventory = InventoryManager(DataLoader(), sources=[str(ini)])

    def hosts(pattern):
        inventory.subset(pattern)
        names = {h.name for h in inventory.get_hosts("all")}
        inventory.subset(None)
        return names

    combined = runner.combine_limits(cli, entry)
    assert hosts(combined) == hosts(cli) & hosts(entry)


def test_entry_args(tmp_path):
    e = Entry(
        "a",
        "/a.yml",
        become=True,
        extra_vars={"n": {"k": [1]}},
        limit="compute",
        tags="t",
    )
    orig = _args(tmp_path)
    a = runner.entry_args(orig, e, drop_core_selectors=True)
    assert a.tags == "t" and a.skip_tags is None
    assert a.limit == "compute" and a.become is True
    assert a.extra_vars == ["a=1", json.dumps({"n": {"k": [1]}})]
    assert orig.extra_vars == ["a=1"] and orig.tags == "core"
    a = runner.entry_args(_args(tmp_path, limit="c1"), e)
    assert a.limit == "c1,&compute"


def test_entry_args_keeps_core_selectors(tmp_path):
    a = runner.entry_args(_args(tmp_path), Entry("a", "/a"))
    assert a.tags == "core" and a.skip_tags == "x"


def test_run_entries_stops_on_failure(tmp_path):
    cmd = _failing_cmd()
    with pytest.raises(SystemExit):
        runner.run_entries(
            cmd, _args(tmp_path), [Entry("a", "/a"), Entry("b", "/b")]
        )
    assert cmd.run_playbooks.call_count == 1


def test_run_entries_continue_on_error(tmp_path):
    cmd = _failing_cmd()
    failed = runner.run_entries(
        cmd,
        _args(tmp_path),
        [Entry("a", "/a"), Entry("b", "/b")],
        continue_on_error=True,
    )
    assert failed == ["a"]
    assert cmd.run_playbooks.call_count == 2


def test_hook_runs_its_stage(tmp_path):
    _registry(tmp_path)
    hook, cmd = _hook()
    _run_hook(hook, _args(tmp_path))
    cmd.run_playbooks.assert_called_once()
    (args, pbs), _ = cmd.run_playbooks.call_args
    assert pbs == [str(tmp_path / "a.yml")]
    assert args.tags is None


@pytest.mark.parametrize(
    "kw,env",
    [
        ({}, "1"),
        ({"check": True}, None),
        ({"list_tasks": True}, None),
        ({"skip_playbooks": True}, None),
    ],
)
def test_hook_skips(tmp_path, monkeypatch, kw, env):
    if env:
        monkeypatch.setenv(hooks.ENV_SKIP, env)
    _registry(tmp_path)
    hook, cmd = _hook()
    _run_hook(hook, _args(tmp_path, **kw))
    cmd.run_playbooks.assert_not_called()


def test_hook_does_nothing_without_file_or_on_failure(tmp_path):
    hook, cmd = _hook()
    _run_hook(hook, _args(tmp_path))
    _registry(tmp_path)
    _run_hook(hook, _args(tmp_path), return_code=3)
    cmd.run_playbooks.assert_not_called()


def test_hook_stops_before_command_on_error(tmp_path):
    hook, _ = _hook()
    _write(
        tmp_path,
        "playbooks:\n  - {name: a, path: gone.yml, stages: [post-deploy]}\n",
    )
    with pytest.raises(SystemExit):
        hook.before(_args(tmp_path))

    missing = str(tmp_path / "typo.yml")
    with pytest.raises(SystemExit):
        hook.before(_args(tmp_path, playbooks_file=missing))
    hook.before(_args(tmp_path, playbooks_file=missing, skip_playbooks=True))

    (tmp_path / "a.yml").touch()
    _write(
        tmp_path,
        "playbooks:\n  - {name: a, path: a.yml, stages: [post-deploy],"
        " limit: 'x,y'}\n",
    )
    with pytest.raises(SystemExit):
        hook.before(_args(tmp_path, limit="p,q"))
    hook.before(_args(tmp_path, limit="p"))

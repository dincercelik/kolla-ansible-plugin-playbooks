import os
import shutil
import subprocess
import sys
import types

import pytest

KOLLA_ANSIBLE = shutil.which(
    "kolla-ansible", path=os.path.dirname(sys.executable)
) or shutil.which("kolla-ansible")

pytestmark = pytest.mark.skipif(
    KOLLA_ANSIBLE is None, reason="kolla-ansible is not installed"
)

STUB = """#!/bin/sh
echo "$*" >> "{log}"
case "$*" in *fail.yml*) exit 2;; esac
"""


@pytest.fixture
def env(tmp_path):
    cfg = tmp_path / "cfg"
    (cfg / "ansible" / "inventory").mkdir(parents=True)
    (cfg / "ansible" / "inventory" / "all-in-one").write_text("")
    for name in ("globals.yml", "passwords.yml"):
        (cfg / name).write_text("---\n")
    for name in ("a.yml", "fail.yml"):
        (cfg / name).write_text("- hosts: localhost\n")
    bindir = tmp_path / "bin"
    bindir.mkdir()
    log = tmp_path / "calls.log"
    stub = bindir / "ansible-playbook"
    stub.write_text(STUB.format(log=log))
    stub.chmod(0o755)
    environ = dict(os.environ)
    environ["PATH"] = "%s:%s" % (bindir, environ["PATH"])
    for var in ("KOLLA_PLAYBOOKS_FILE", "KOLLA_PLAYBOOKS_SKIP"):
        environ.pop(var, None)
    return types.SimpleNamespace(cfg=cfg, environ=environ, log=log)


def _registry(env, body):
    (env.cfg / "playbooks.yml").write_text("playbooks:\n" + body)


def _kolla(env, *args):
    return subprocess.run(
        [KOLLA_ANSIBLE, *args],
        env=env.environ,
        capture_output=True,
        text=True,
        check=False,
    )


def _run(env, *args):
    proc = _kolla(env, *args, "--configdir", str(env.cfg))
    calls = env.log.read_text().splitlines() if env.log.exists() else []
    return proc, calls


def test_cli_registers_commands(env):
    _registry(env, "  - {name: a, path: a.yml, stages: [post-deploy]}\n")
    proc, _ = _run(env, "playbook", "list", "-f", "value")
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.split()[0] == "a"


@pytest.mark.parametrize(
    "command", [("deploy",), ("playbook", "run"), ("playbook", "list")]
)
def test_help(env, command):
    proc = _kolla(env, *command, "--help")
    assert proc.returncode == 0, proc.stderr
    assert "--playbooks-file" in proc.stdout


def test_deploy_runs_post_deploy_entries(env):
    _registry(
        env,
        "  - {name: a, path: a.yml, stages: [post-deploy], limit: compute,\n"
        "     extra_vars: {x: {y: 1}}}\n"
        "  - {name: gone, path: /nonexistent.yml, enabled: false}\n"
        "  - {name: up, path: a.yml, stages: [post-upgrade]}\n",
    )
    proc, calls = _run(env, "deploy", "-l", "compute01", "-t", "nova")
    assert proc.returncode == 0, proc.stderr
    assert len(calls) == 2
    core, post = calls
    assert "kolla_action=deploy" in core and "--tags nova" in core
    assert post.endswith(str(env.cfg / "a.yml"))
    assert "@%s" % (env.cfg / "globals.yml") in post
    assert "--limit compute01,&compute" in post
    assert '{"x": {"y": 1}}' in post
    assert "--tags" not in post


def test_bad_registry_stops_deploy_before_core_run(env):
    _registry(env, "  - {name: a, path: gone.yml, stages: [post-deploy]}\n")
    proc, calls = _run(env, "deploy")
    assert proc.returncode == 1
    assert calls == []
    proc, calls = _run(env, "deploy", "--skip-playbooks")
    assert proc.returncode == 0, proc.stderr
    assert len(calls) == 1


def test_missing_named_registry_stops_deploy(env):
    typo = str(env.cfg / "typo")
    proc, calls = _run(env, "deploy", "--playbooks-file", typo)
    assert proc.returncode == 1
    assert "cannot read" in proc.stderr
    assert calls == []
    env.environ["KOLLA_PLAYBOOKS_FILE"] = typo
    proc, calls = _run(env, "deploy")
    assert proc.returncode == 1
    assert calls == []


def test_mistyped_stage_is_an_error(env):
    _registry(env, "  - {name: a, path: a.yml, stages: [post-deploy]}\n")
    proc, calls = _run(env, "playbook", "run", "--stage", "post-deploys")
    assert proc.returncode == 1
    assert "unknown stage" in proc.stderr
    assert calls == []
    for command in ("run", "list"):
        proc, calls = _run(env, "playbook", command, "--stage", "maintnance")
        assert proc.returncode == 1, command
        assert "no playbook lists the stage" in proc.stderr
        assert calls == []


def test_uncombinable_limit_stops_run_before_anything(env):
    _registry(
        env,
        "  - {name: a, path: a.yml}\n"
        "  - {name: b, path: a.yml, limit: 'compute,storage'}\n",
    )
    proc, calls = _run(env, "playbook", "run", "-l", "c1,c2")
    assert proc.returncode == 1
    assert "playbook 'b'" in proc.stderr
    assert calls == []


def test_failed_post_playbook_fails_command(env):
    _registry(env, "  - {name: f, path: fail.yml, stages: [post-deploy]}\n")
    proc, calls = _run(env, "deploy")
    assert proc.returncode == 2
    assert len(calls) == 2


def test_playbook_run_continue_on_error(env):
    _registry(
        env,
        "  - {name: f, path: fail.yml}\n  - {name: a, path: a.yml}\n",
    )
    proc, calls = _run(env, "playbook", "run", "--continue-on-error")
    assert proc.returncode == 1
    assert len(calls) == 2

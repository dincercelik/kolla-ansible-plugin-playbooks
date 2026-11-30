import dataclasses
import json
import os

import yaml

ENV_FILE = "KOLLA_PLAYBOOKS_FILE"
DEFAULT_FILENAME = "playbooks.yml"

HOOKED_COMMANDS = (
    "bootstrap-servers",
    "deploy",
    "deploy-containers",
    "reconfigure",
    "upgrade",
)
AUTO_STAGES = tuple("post-%s" % c for c in HOOKED_COMMANDS)


class ConfigError(Exception):
    pass


@dataclasses.dataclass
class Entry:
    name: str
    path: str
    become: bool = False
    enabled: bool = True
    extra_vars: dict = dataclasses.field(default_factory=dict)
    limit: str | None = None
    stages: list = dataclasses.field(default_factory=list)
    tags: str | None = None


_ALLOWED_KEYS = frozenset(f.name for f in dataclasses.fields(Entry))


def add_file_arg(parser):
    parser.add_argument(
        "--playbooks-file",
        metavar="FILE",
        help="playbook registry file (default: $%s or <configdir>/%s)"
        % (ENV_FILE, DEFAULT_FILENAME),
    )


def resolve_file(config_dir, override=None):
    path = override or os.environ.get(ENV_FILE)
    if path:
        return os.path.abspath(path), True
    return os.path.abspath(os.path.join(config_dir, DEFAULT_FILENAME)), False


def _as_str_list(value, field, name):
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, list) and all(isinstance(v, str) for v in value):
        return value
    raise ConfigError(
        "playbook %r: %r must be a string or list of strings" % (name, field)
    )


def check_stage(stage, entries=None):
    if stage.startswith("post-") and stage not in AUTO_STAGES:
        raise ConfigError(
            "unknown stage %r; automatic stages are %s (use a name without "
            "'post-' for a manual-only stage)"
            % (stage, ", ".join(AUTO_STAGES))
        )
    if (
        entries is not None
        and stage not in AUTO_STAGES
        and not any(stage in e.stages for e in entries)
    ):
        raise ConfigError("no playbook lists the stage %r" % stage)


def _extra_vars(value, name):
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ConfigError("playbook %r: 'extra_vars' must be a mapping" % name)
    try:
        json.dumps(value)
    except (TypeError, ValueError) as e:
        raise ConfigError(
            "playbook %r: 'extra_vars' must be plain YAML data (%s); "
            "quote dates and other special values" % (name, e)
        ) from None
    return value


def _stages(value, name):
    stages = _as_str_list(value, "stages", name)
    for stage in stages:
        try:
            check_stage(stage)
        except ConfigError as e:
            raise ConfigError("playbook %r: %s" % (name, e)) from None
    return stages


def _tags(value, name):
    return ",".join(_as_str_list(value, "tags", name)) or None


def parse(data, config_dir):
    if data is None:
        return []
    if not isinstance(data, dict) or set(data) - {"playbooks"}:
        raise ConfigError("top level must be a mapping with a 'playbooks' key")
    raw = data.get("playbooks")
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ConfigError("'playbooks' must be a list")

    entries = []
    seen = set()
    for idx, item in enumerate(raw):
        if not isinstance(item, dict):
            raise ConfigError("playbooks[%d] must be a mapping" % idx)
        name = item.get("name")
        if not isinstance(name, str) or not name:
            raise ConfigError(
                "playbooks[%d]: 'name' must be a non-empty "
                "string (quote it if it looks like a boolean)" % idx
            )
        unknown = set(item) - _ALLOWED_KEYS
        if unknown:
            raise ConfigError(
                "playbook %r: unknown keys: %s"
                % (name, ", ".join(sorted(unknown)))
            )
        if name in seen:
            raise ConfigError("duplicate playbook name %r" % name)
        seen.add(name)

        path = item.get("path")
        if not isinstance(path, str) or not path:
            raise ConfigError("playbook %r: 'path' is required" % name)
        path = os.path.abspath(
            os.path.join(config_dir, os.path.expanduser(path))
        )

        for key in ("become", "enabled"):
            if key in item and not isinstance(item[key], bool):
                raise ConfigError(
                    "playbook %r: %r must be a boolean" % (name, key)
                )
        limit = item.get("limit")
        if limit is not None and not isinstance(limit, str):
            raise ConfigError("playbook %r: 'limit' must be a string" % name)

        entries.append(
            Entry(
                name=name,
                path=path,
                become=item.get("become", False),
                enabled=item.get("enabled", True),
                extra_vars=_extra_vars(item.get("extra_vars"), name),
                limit=limit,
                stages=_stages(item.get("stages"), name),
                tags=_tags(item.get("tags"), name),
            )
        )
    return entries


def load(path, config_dir):
    try:
        with open(path, "rb") as f:
            data = yaml.safe_load(f)
    except OSError as e:
        raise ConfigError("cannot read %s: %s" % (path, e)) from e
    except yaml.YAMLError as e:
        raise ConfigError("cannot parse %s: %s" % (path, e)) from e
    return parse(data, config_dir)


def check_files(entries):
    for e in entries:
        if not (os.path.isfile(e.path) and os.access(e.path, os.R_OK)):
            raise ConfigError(
                "playbook %r: file %s is not readable" % (e.name, e.path)
            )


def select(entries, names=None, stage=None):
    if names:
        known = {e.name for e in entries}
        missing = [n for n in names if n not in known]
        if missing:
            raise ConfigError("unknown playbook(s): %s" % ", ".join(missing))
        chosen = [e for e in entries if e.name in names]
        outside = [e.name for e in chosen if stage and stage not in e.stages]
        if outside:
            raise ConfigError(
                "playbook(s) not in stage %r: %s" % (stage, ", ".join(outside))
            )
        return chosen
    chosen = [e for e in entries if e.enabled]
    if stage:
        chosen = [e for e in chosen if stage in e.stages]
    return chosen

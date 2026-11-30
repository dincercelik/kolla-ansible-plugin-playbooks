import copy
import json
import logging

from ansible.inventory.manager import split_host_pattern

LOG = logging.getLogger(__name__)


class LimitError(Exception):
    pass


def _plain(terms):
    return [t for t in terms if t[0] not in "!&"]


def combine_limits(cli_limit, entry_limit):
    if not cli_limit:
        return entry_limit
    if not entry_limit:
        return cli_limit
    cli = split_host_pattern(cli_limit)
    entry = split_host_pattern(entry_limit)
    if not _plain(cli) or not _plain(entry):
        return ",".join(cli + entry)
    for narrow, base in ((entry, cli), (cli, entry)):
        first, *more = _plain(narrow)
        if not more and not first.startswith("@"):
            rest = [t for t in narrow if t != first]
            return ",".join([*base, "&" + first, *rest])
    raise LimitError(
        "cannot combine --limit %r with the entry limit %r; one side "
        "must name a single host or group, or only exclude hosts"
        % (cli_limit, entry_limit)
    )


def check_limits(entries, cli_limit):
    for e in entries:
        try:
            combine_limits(cli_limit, e.limit)
        except LimitError as err:
            raise LimitError("playbook %r: %s" % (e.name, err)) from None


def entry_args(parsed_args, entry, drop_core_selectors=False):
    args = copy.copy(parsed_args)
    if drop_core_selectors:
        args.tags = None
        args.skip_tags = None
    if entry.tags is not None:
        args.tags = entry.tags
    args.limit = combine_limits(parsed_args.limit, entry.limit)
    args.become = parsed_args.become or entry.become
    args.extra_vars = list(parsed_args.extra_vars or [])
    if entry.extra_vars:
        args.extra_vars.append(json.dumps(entry.extra_vars))
    return args


def run_entries(
    command,
    parsed_args,
    entries,
    continue_on_error=False,
    drop_core_selectors=False,
):
    failed = []
    for i, entry in enumerate(entries, 1):
        LOG.info(
            "[%d/%d] Running playbook %s (%s)",
            i,
            len(entries),
            entry.name,
            entry.path,
        )
        args = entry_args(parsed_args, entry, drop_core_selectors)
        try:
            command.run_playbooks(args, [entry.path])
        except SystemExit as e:
            LOG.error(
                "Playbook %s failed (exit %s), %s",
                entry.name,
                e.code,
                "continuing" if continue_on_error else "stopping",
            )
            if not continue_on_error:
                raise
            failed.append(entry.name)
    return failed

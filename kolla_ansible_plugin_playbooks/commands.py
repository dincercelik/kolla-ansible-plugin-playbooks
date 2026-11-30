import os

from cliff.command import Command
from cliff.lister import Lister
from kolla_ansible import ansible as ka_ansible
from kolla_ansible.cli.commands import KollaAnsibleMixin

from kolla_ansible_plugin_playbooks import config
from kolla_ansible_plugin_playbooks import runner


def _add_registry_args(parser):
    config.add_file_arg(parser)
    parser.add_argument(
        "--stage",
        help="only entries listing this stage (e.g. post-deploy)",
    )


def _load(parsed_args):
    config_dir = os.path.abspath(parsed_args.kolla_config_path)
    path, _ = config.resolve_file(config_dir, parsed_args.playbooks_file)
    try:
        entries = config.load(path, config_dir)
        if parsed_args.stage:
            config.check_stage(parsed_args.stage, entries)
    except config.ConfigError as e:
        raise SystemExit("ERROR: %s" % e) from None
    return entries


class PlaybookList(Lister):
    """List playbooks registered in playbooks.yml"""

    def get_parser(self, prog_name):
        parser = super().get_parser(prog_name)
        ka_ansible.add_kolla_ansible_args(parser)
        _add_registry_args(parser)
        return parser

    def take_action(self, parsed_args):
        entries = _load(parsed_args)
        if parsed_args.stage:
            entries = [e for e in entries if parsed_args.stage in e.stages]
        columns = ("Name", "Path", "Stages", "Enabled")
        rows = [
            (e.name, e.path, ",".join(e.stages) or "-", e.enabled)
            for e in entries
        ]
        return columns, rows


class PlaybookRun(KollaAnsibleMixin, Command):
    """Run playbooks registered in playbooks.yml"""

    def get_parser(self, prog_name):
        parser = super().get_parser(prog_name)
        group = parser.add_argument_group("Playbook registry")
        _add_registry_args(group)
        group.add_argument(
            "--continue-on-error",
            action="store_true",
            help="keep running remaining playbooks after a failure",
        )
        group.add_argument(
            "names",
            nargs="*",
            metavar="NAME",
            help="entries to run (default: all enabled entries)",
        )
        return parser

    def take_action(self, parsed_args):
        if parsed_args.playbook:
            raise SystemExit(
                "ERROR: -p/--playbook is not supported here; "
                "add the playbook to playbooks.yml instead"
            )
        entries = _load(parsed_args)
        try:
            chosen = config.select(
                entries, parsed_args.names, parsed_args.stage
            )
            config.check_files(chosen)
            runner.check_limits(chosen, parsed_args.limit)
        except (config.ConfigError, runner.LimitError) as e:
            raise SystemExit("ERROR: %s" % e) from None
        if not chosen:
            self.app.LOG.warning("No playbooks selected")
        failed = runner.run_entries(
            self,
            parsed_args,
            chosen,
            continue_on_error=parsed_args.continue_on_error,
        )
        if failed:
            raise SystemExit("ERROR: failed playbooks: %s" % ", ".join(failed))

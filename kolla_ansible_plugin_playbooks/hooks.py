import logging
import os

from cliff import hooks

from kolla_ansible_plugin_playbooks import config
from kolla_ansible_plugin_playbooks import runner

LOG = logging.getLogger(__name__)
ENV_SKIP = "KOLLA_PLAYBOOKS_SKIP"


class PostActionHook(hooks.CommandHook):
    @property
    def stage(self):
        return "post-%s" % self.cmd.cmd_name

    def get_parser(self, parser):
        group = parser.add_argument_group("Playbook registry")
        group.add_argument(
            "--skip-playbooks",
            action="store_true",
            help="do not run %s entries from playbooks.yml (also: %s=1)"
            % (self.stage, ENV_SKIP),
        )
        config.add_file_arg(group)
        return parser

    def get_epilog(self):
        return None

    def _skip_reason(self, parsed_args):
        if parsed_args.skip_playbooks:
            return "--skip-playbooks given"
        if os.environ.get(ENV_SKIP, "").lower() in ("1", "true", "yes"):
            return "%s is set" % ENV_SKIP
        if parsed_args.check:
            return "--check mode"
        if parsed_args.list_tasks:
            return "--list-tasks mode"

    def before(self, parsed_args):
        self._entries = []
        config_dir = os.path.abspath(parsed_args.kolla_config_path)
        path, explicit = config.resolve_file(
            config_dir, parsed_args.playbooks_file
        )
        if not explicit and not os.path.exists(path):
            LOG.debug("No playbook registry at %s", path)
            return
        reason = self._skip_reason(parsed_args)
        if reason:
            LOG.info("Skipping %s playbooks: %s", self.stage, reason)
            return
        try:
            entries = config.select(
                config.load(path, config_dir), stage=self.stage
            )
            config.check_files(entries)
            runner.check_limits(entries, parsed_args.limit)
        except (config.ConfigError, runner.LimitError) as e:
            raise SystemExit(
                "ERROR: %s (fix it, or pass --skip-playbooks)" % e
            ) from None
        self._entries = entries

    def after(self, parsed_args, return_code):
        if return_code or not self._entries:
            return
        LOG.info(
            "%s finished; running %s playbooks: %s",
            self.cmd.cmd_name,
            self.stage,
            ", ".join(e.name for e in self._entries),
        )
        try:
            runner.run_entries(
                self.cmd, parsed_args, self._entries, drop_core_selectors=True
            )
        except SystemExit:
            LOG.error(
                "%s itself succeeded, but its %s playbooks did not",
                self.cmd.cmd_name,
                self.stage,
            )
            raise

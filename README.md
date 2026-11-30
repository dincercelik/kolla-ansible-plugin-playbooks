# kolla-ansible-plugin-playbooks

Operators often use playbooks for day-to-day tasks such as host hardening,
updates, and cloud resource management. This plugin runs them with
kolla-ansible's inventory, globals, and passwords, either manually or
after selected commands.

## Installation

Install into the kolla-ansible virtualenv:

    <kolla-ansible venv>/bin/pip install kolla-ansible-plugin-playbooks

It requires Python 3.11 or newer and supports all maintained
kolla-ansible series. Because it uses kolla-ansible internals, verify it
after upgrades with `kolla-ansible playbook list`.

## Example

```yaml
playbooks:
  - name: os-hardening
    path: playbooks/os-hardening.yml
    become: true
    stages: [post-bootstrap-servers, post-upgrade]

  - name: os-updates
    path: playbooks/os-updates.yml
    become: true
    extra_vars:
      reboot: false
    stages: maintenance
```

With this file at `/etc/kolla/playbooks.yml`, `os-hardening.yml` runs
after `bootstrap-servers` and `upgrade`. Run `os-updates.yml` manually
with `kolla-ansible playbook run --stage maintenance`. Relative paths
resolve from the config directory.

`etc/kolla/playbooks.yml` is a complete example registry.

## Run playbooks manually

    kolla-ansible playbook list
    kolla-ansible playbook run [NAME] [--stage STAGE]

`playbook run` accepts normal kolla-ansible options (`--check`,
`--configdir`, `-e`, `-i`, `-l`, etc.) but not `-p/--playbook`; register
playbooks instead. The default registry is `<configdir>/playbooks.yml`.
Override it with `--playbooks-file` or `KOLLA_PLAYBOOKS_FILE`.
Use `--continue-on-error` to keep running entries after a failure.

## Configure the registry

Define one `playbooks` list. Entries run in file order; each needs a
`name` and `path`.

| Key          | Type           | Default  | Meaning |
|--------------|----------------|----------|---------|
| `name`       | string         | required | Unique name, for `playbook run NAME`. |
| `path`       | string         | required | Playbook path, relative to the config directory. `~` works. |
| `become`     | boolean        | `false`  | Run with `--become`. |
| `enabled`    | boolean        | `true`   | If false, only run when named. |
| `extra_vars` | mapping        | `{}`     | Extra variables. |
| `limit`      | string         | none     | Run only on these hosts. |
| `stages`     | string or list | none     | When it runs (see below). |
| `tags`       | string or list | none     | Run only these tags. |

Entry values take precedence: `extra_vars` override `-e`, non-empty
`tags` replace `-t`, `limit` narrows `-l`, and `become` can add but not
remove `-b`. Keep secrets in `passwords.yml` or a vault, not `extra_vars`.

### Stages

Automatic stages are `post-bootstrap-servers`, `post-deploy`,
`post-deploy-containers`, `post-reconfigure` and `post-upgrade`. Other
names, such as `maintenance`, are manual stages selected with
`playbook run --stage maintenance`.

Unknown `post-` stages, unused manual stages, and named entries outside
the requested stage are errors.

## Automatic runs

After a matching command succeeds, its enabled entries run in file order.
They inherit the command's inventory, config, vault password, `-e`,
`--limit`, `--become` and verbosity, but not `--tags` or `--skip-tags`.

Before deployment, invalid registry data, missing selected playbooks, or
incompatible limits stop the command. A failed post-stage playbook also
fails the command.

Skip automatic runs with `--skip-playbooks` or `KOLLA_PLAYBOOKS_SKIP=1`.
They are also skipped in `--check` or `--list-tasks` mode and if the
default registry is absent. Manual commands always load the registry.
Explicit files must exist for manual commands and non-skipped automatic
runs.

## License

Apache License 2.0. See `LICENSE`.

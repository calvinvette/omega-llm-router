# Build and maintenance commands

Run `make` for the command list. Install Python 3.12 or newer and uv. The locked developer environment selects Python 3.13. Image targets need Podman or Docker.

| Area | Examples | Outcome |
| --- | --- | --- |
| Discovery | `make help` | Print documented targets |
| Settings | `make configure-init`, `make configure-setup`, `make configure-setup-ci` | Default, interactive or noninteractive validated setup |
| Local changes | `make configure-status`, `make configure-edit`, `make configure-update KEY=ENGINE VALUE=docker` | Inspect, edit or update non-secret settings |
| Development | `make install`, `make dev` | Sync tools, then validate the sample policy |
| Tests | `make test`, `make test-cov` | Unit tests and Python coverage |
| Checks | `make lint`, `make type-check`, `make quality` | Read-only style and typing checks, then the fast test suite |
| Maintenance | `make lint-fix`, `make format`, `make clean` | Apply fixes, format Python or remove checker caches |
| Containers | `make docker-build`, `make docker-run`, `make smoke` | Build, run or verify the local image |
| Registry | `make docker-tag`, `make docker-push`, `make docker-build-push` | Tag and publish an approved image |
| Deployment | `make deploy-image`, `make deploy` | Publish or run a specified executable |

## Configuration and development

`scripts/config-manager` uses [the manifest](../config/config-manifest.json) and `scripts/settings.py`. Review `.env.example`, then initialize a private `.env`. The manager preserves developer comments and values. Use unquoted literal assignments, one per line. Environment variables override saved values for image commands.

```sh
make help
make configure-init
scripts/config-manager update -k ENGINE -v docker --dry-run
make configure-update KEY=ENGINE VALUE=podman
make configure-status
make install
make quality
make test-cov
```

For interactive setup use `make configure-setup` or `EDITOR=vim make configure-edit`. Use `make configure-setup-ci` on a clean runner. `make quality` runs `make lint`, `make type-check` and `make test`. Use `make lint-fix format` before review and `make clean` to clear caches. Use `make dev` for an offline policy check.

## Images and release

`scripts/containers.py` checks the chosen engine and executes it directly. The run target requires the private configuration in the [deployment guide](DEPLOYMENT.md). Select a development tag with `IMAGE`.

```sh
make docker-build
make smoke
make docker-run
```

Registry and deployment targets require explicit destinations. The following examples perform external operations only when run with real operator-supplied values.

```sh
export REMOTE_IMAGE=registry.example.test/omega/llm-router:reviewed
make docker-tag docker-push
# Alternatively build and publish in order.
make docker-build-push
# Release alias for build, tag and publish.
make deploy-image
make deploy DEPLOY_SCRIPT=/opt/operations/deploy-reviewed-image
```

CI builds locally without publishing. No cluster, registry or deployment script is provisioned here.

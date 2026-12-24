"""Render-level test helper: validate, materialize and optionally write imports.

Product code calls the steps separately (deploy.validate_component,
deploy.database_preflight, deploy.check_selected_keys, then render.materialize)
so the database preflight runs between validation and generation. Tests that
only exercise rendering use this shortcut, without the database preflight.
Without an installed owner, each @@sha256:...@@ gets a synthetic digest.
"""

import yaml
from deployment import common, deploy, templates
from deployment.render import (
    effective_config,
    effective_documents,
    load_config,
    materialize,
    validate_component_config,
    write_file_archives,
)


def materialize_and_render(
    files_dir=None,
    write_archives=True,
    config_path=None,
    manifests=None,
    component=None,
    extra_volumes=None,
    extra_secrets=(),
):
    """Validate, create allowed missing secrets, return the YAML and optionally write imports."""
    config_path = config_path or (common.ROOT / "config.yaml")
    if not config_path.exists():
        raise common.DeployError(f"Missing {config_path}")
    files_dir = files_dir or common.BUILD / "files"
    config = load_config(config_path)
    if component:
        validate_component_config(config, component, config_path)
        config = effective_config(config, config_path, component)
    documents = effective_documents(
        config,
        config_path,
        manifests or (common.ROOT / "manifests"),
        component,
        extra_volumes or {},
        [doc["metadata"]["name"] for doc in extra_secrets],
    )
    deploy.check_selected_keys(config, config_path, documents, component)
    documents, volumes = materialize(
        config,
        config_path,
        documents,
        files_dir,
        extra_volumes,
        component,
        extra_secrets,
        {name: "0" * 64 for name in templates.digests(config)},
    )
    if write_archives:
        write_file_archives(volumes, files_dir)
    return yaml.safe_dump_all(documents, sort_keys=False)

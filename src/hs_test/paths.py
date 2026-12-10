#+FHDR--------------------------------------------------------------------
# Copyright 2025-2026 Hasunosora IC Design Club
# SPDX-License-Identifier: Apache-2.0
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
# http://www.apache.org/licenses/LICENSE-2.0
#-------------------------------------------------------------------------
# FILE NAME: paths.py
# AUTHOR:    Onodera Tsusaki
# EMAIL:     apertureelectronic@outlook.com
#-------------------------------------------------------------------------
# RELEASE VERSION: 1.0
# VERSION DESCRIPTION: First Edition
#-------------------------------------------------------------------------
# RELEASES:
# VERSION    AUTHOR        RELEASE DATE  DESCRIPTION
# 1.0        O. Tsusaki    2026/12/10    First Edition
#-------------------------------------------------------------------------
# PURPOSE: Dynamic host IP repository path and bundled asset resolution
#
#-FHDR--------------------------------------------------------------------

from __future__ import annotations

import os
from importlib import resources
from pathlib import Path

# Environment variables allowing explicit host repository overrides
ENV_REPO_ROOT = "HS_REPO_ROOT"
ENV_CORES_ROOT = "HS_CORES_ROOT"

# Host repository discovery markers and default relative paths
REPO_MARKERS: tuple[str, ...] = ("fusesoc.conf", "pyproject.toml", ".git")
DEFAULT_CORES_SUBDIR = "proj"
DEFAULT_BUILD_SUBDIR = Path("build") / "pytest"
DEFAULT_SIM_CONFIG_REL = Path("test") / "sim_config.yaml"
DEFAULT_WAVE_SCRIPTS_REL = Path("test") / "wave_scripts"
VERIBLE_RULES_FILENAME = ".rules.verible_lint"
FUSESOC_CONF_FILENAME = "fusesoc.conf"

# Package-bundled fallback asset locations inside `hs_test`
PACKAGE_NAME = "hs_test"
DATA_SUBDIR = "data"
WAVE_SCRIPTS_SUBDIR = "wave_scripts"
PACKAGED_SIM_CONFIG = "sim_config.yaml"
PACKAGED_VERIBLE_RULES = "verible_lint.rules"

_configured_repo_root: Path | None = None


def set_repo_root(path: Path | None) -> None:
    """Set or clear the active host IP repository root for this process."""
    global _configured_repo_root
    _configured_repo_root = path.expanduser().resolve() if path is not None else None


def get_repo_root(start: Path | None = None) -> Path:
    """Resolve the active host IP repository root dynamically.

    Resolution order:
    1. Explicit root registered via ``set_repo_root()`` (e.g. pytest ``config.rootpath``).
    2. ``HS_REPO_ROOT`` environment variable.
    3. Nearest ancestor of ``start`` (default: CWD) containing a repository marker.
    """
    if _configured_repo_root is not None:
        return _configured_repo_root

    env_root = os.environ.get(ENV_REPO_ROOT)
    if env_root:
        return Path(env_root).expanduser().resolve()

    origin = (start or Path.cwd()).resolve()
    for candidate in (origin, *origin.parents):
        if any((candidate / marker).exists() for marker in REPO_MARKERS):
            return candidate
    return origin


def get_cores_root(repo_root: Path | None = None) -> Path:
    """Resolve the host repository's FuseSoC cores directory."""
    env_cores = os.environ.get(ENV_CORES_ROOT)
    if env_cores:
        return Path(env_cores).expanduser().resolve()
    root = get_repo_root() if repo_root is None else repo_root.resolve()
    return root / DEFAULT_CORES_SUBDIR


def get_fusesoc_conf(repo_root: Path | None = None) -> Path:
    """Return the expected ``fusesoc.conf`` path for the host repository."""
    root = get_repo_root() if repo_root is None else repo_root.resolve()
    return root / FUSESOC_CONF_FILENAME


def get_build_root(repo_root: Path | None = None) -> Path:
    """Return the default pytest/FuseSoC build root for the host repository."""
    root = get_repo_root() if repo_root is None else repo_root.resolve()
    return root / DEFAULT_BUILD_SUBDIR


def _packaged_path(*parts: str) -> Path:
    return Path(str(resources.files(PACKAGE_NAME).joinpath(*parts)))


def get_default_sim_config_path(repo_root: Path | None = None) -> Path:
    """Return project-local ``test/sim_config.yaml`` if present, else the bundled default."""
    root = get_repo_root() if repo_root is None else repo_root.resolve()
    local_cfg = root / DEFAULT_SIM_CONFIG_REL
    if local_cfg.is_file():
        return local_cfg
    return _packaged_path(DATA_SUBDIR, PACKAGED_SIM_CONFIG)


def get_verible_rules_file(repo_root: Path | None = None) -> Path:
    """Return project-local ``.rules.verible_lint`` if present, else the bundled default."""
    root = get_repo_root() if repo_root is None else repo_root.resolve()
    local_rules = root / VERIBLE_RULES_FILENAME
    if local_rules.is_file():
        return local_rules
    return _packaged_path(DATA_SUBDIR, PACKAGED_VERIBLE_RULES)


def get_wave_script_path(filename: str, repo_root: Path | None = None) -> Path:
    """Return project-local waveform TCL override if present, else the bundled script."""
    root = get_repo_root() if repo_root is None else repo_root.resolve()
    local_script = root / DEFAULT_WAVE_SCRIPTS_REL / filename
    if local_script.is_file():
        return local_script
    return _packaged_path(WAVE_SCRIPTS_SUBDIR, filename)

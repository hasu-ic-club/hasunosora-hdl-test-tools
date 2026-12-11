#+FHDR--------------------------------------------------------------------
# Copyright 2025-2026 Hasunosora IC Design Club
# SPDX-License-Identifier: Apache-2.0
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
# http://www.apache.org/licenses/LICENSE-2.0
#-------------------------------------------------------------------------
# FILE NAME: __init__.py
# AUTHOR:    Onodera Tsusaki
# EMAIL:     apertureelectronic@outlook.com
#-------------------------------------------------------------------------
# RELEASE VERSION: 1.0
# VERSION DESCRIPTION: First Edition
#-------------------------------------------------------------------------
# RELEASES:
# VERSION    AUTHOR        RELEASE DATE  DESCRIPTION
# 1.0        O. Tsusaki    2026/12/11    First Edition
#-------------------------------------------------------------------------
# PURPOSE: Simulator runner dispatcher and exports for hs_test.runners
#
#-FHDR--------------------------------------------------------------------

from __future__ import annotations

import shutil
from collections.abc import Mapping
from pathlib import Path

from hs_test.runners import modelsim, vcs, xcelium
from hs_test.runners.common import (
    MODELSIM_TOOLS,
    SUPPORTED_SIMULATORS,
    ResolvedSimTarget,
    SimExecutionResult,
    build_core_manager,
    execute_plan,
    needs_runner,
    resolve_sim_target,
)


def run_sim(
    target_info: ResolvedSimTarget,
    *,
    tool: str,
    build_root: Path,
    wave_format: str | None = None,
    tb_dir: Path | None = None,
    extra_env: Mapping[str, str] | None = None,
    repo_root: Path,
) -> SimExecutionResult:
    """Build and execute a simulator plan inside ``build_root``."""
    work_dir = build_root / f"sim-{tool}"

    if tool == "xcelium":
        plan = xcelium.build_plan(
            target_info,
            repo_root=repo_root,
            wave_format=wave_format,
            xrun_bin=shutil.which("xrun"),
        )
    elif tool == "vcs":
        plan = vcs.build_plan(
            target_info,
            repo_root=repo_root,
            wave_format=wave_format,
        )
    elif tool in MODELSIM_TOOLS:
        plan = modelsim.build_plan(
            target_info,
            repo_root=repo_root,
            wave_format=wave_format,
        )
    else:
        supported = ", ".join(SUPPORTED_SIMULATORS)
        raise ValueError(f"Unsupported runner tool '{tool}' (supported: {supported})")

    return execute_plan(
        target_info,
        plan,
        work_dir=work_dir,
        repo_root=repo_root,
        tb_dir=tb_dir,
        extra_env=extra_env,
    )


__all__ = [
    "ResolvedSimTarget",
    "build_core_manager",
    "needs_runner",
    "resolve_sim_target",
    "run_sim",
]

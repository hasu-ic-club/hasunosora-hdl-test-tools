#+FHDR--------------------------------------------------------------------
# Copyright 2025-2026 Hasunosora IC Design Club
# SPDX-License-Identifier: Apache-2.0
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
# http://www.apache.org/licenses/LICENSE-2.0
#-------------------------------------------------------------------------
# FILE NAME: suites.py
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
# PURPOSE: Reusable pytest lint and simulation test entry points for IP repos
#
#-FHDR--------------------------------------------------------------------

from __future__ import annotations

from pathlib import Path

import pytest

from hs_test.case_loader import SimTestCase, discover_sim_cases
from hs_test.fusesoc_runner import run_fusesoc_sim
from hs_test.lint_runner import SUPPORTED_LINTERS, discover_lint_cores, lint_core
from hs_test.pytest_plugin import resolve_session_config, sim_config_path
from hs_test.sim_config import ENV_SIM_CONFIG_JSON, load_sim_config


def pytest_generate_tests(metafunc: pytest.Metafunc) -> None:
    """Parametrize ``lint_core_vlnv`` and ``sim_case`` dynamically per host repo."""
    if "lint_core_vlnv" in metafunc.fixturenames:
        cores = discover_lint_cores(repo_root=metafunc.config.rootpath)
        metafunc.parametrize("lint_core_vlnv", cores)

    if "sim_case" in metafunc.fixturenames:
        raw_cases = metafunc.config.getoption("--cases")
        cases_paths = (
            [Path(p.strip()) for p in str(raw_cases).split(",") if p.strip()]
            if raw_cases
            else None
        )
        cases = discover_sim_cases(cases_paths=cases_paths)
        metafunc.parametrize("sim_case", cases, ids=[case.full_id for case in cases])


@pytest.mark.lint
@pytest.mark.parametrize("linter", SUPPORTED_LINTERS)
def test_core_lint(
    request: pytest.FixtureRequest,
    lint_core_vlnv: str,
    linter: str,
) -> None:
    enabled = [
        t.strip() for t in str(request.config.getoption("--lint-tools")).split(",") if t.strip()
    ]
    if linter not in enabled:
        pytest.skip(f"{linter} disabled via --lint-tools")
    skip_reason = lint_core(lint_core_vlnv, linter, repo_root=request.config.rootpath)
    if skip_reason:
        pytest.skip(skip_reason)


@pytest.mark.sim
def test_sim(request: pytest.FixtureRequest, sim_case: SimTestCase) -> None:
    config = request.config
    _, cli_overrides = resolve_session_config(config)

    # Precedence: defaults < profile < per-case sim overrides < CLI overrides
    resolved = load_sim_config(
        config_path=sim_config_path(config),
        profile=str(config.getoption("--profile")),
        overrides={**sim_case.sim, **cli_overrides},
    )
    run_fusesoc_sim(
        sim_case.core,
        target=sim_case.target,
        tool=str(config.getoption("--tool")),
        params=sim_case.params,
        waves=bool(config.getoption("--waves")),
        wave_format=str(config.getoption("--wave-format")),
        tb_dir=sim_case.source.parent,
        extra_env={ENV_SIM_CONFIG_JSON: resolved.to_json()},
        repo_root=config.rootpath,
    )

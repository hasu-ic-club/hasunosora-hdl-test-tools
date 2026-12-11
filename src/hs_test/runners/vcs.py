#+FHDR--------------------------------------------------------------------
# Copyright 2025-2026 Hasunosora IC Design Club
# SPDX-License-Identifier: Apache-2.0
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
# http://www.apache.org/licenses/LICENSE-2.0
#-------------------------------------------------------------------------
# FILE NAME: vcs.py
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
# PURPOSE: Synopsys VCS 3-stage runner supporting SystemVerilog and mixed-language
#
#-FHDR--------------------------------------------------------------------

from __future__ import annotations

from pathlib import Path
from typing import Any

from hs_test.paths import get_wave_script_path
from hs_test.runners.common import (
    SV_FILE_TYPE_PREFIX,
    ResolvedSimTarget,
    SimExecutionPlan,
    format_scalar,
    get_cocotb_lib_path,
    normalize_option_list,
)


def _vhdl_std_flag(file_type: str) -> list[str]:
    if file_type.endswith("-2008"):
        return ["-vhdl08"]
    if file_type.endswith("-87"):
        return ["-vhdl87"]
    if file_type.endswith("-93"):
        return []
    return ["-vhdl08"]


def build_plan(
    target_info: ResolvedSimTarget,
    *,
    repo_root: Path,
    wave_format: str | None = None,
) -> SimExecutionPlan:
    """Build Synopsys VCS 3-stage analysis, elaboration, and run commands."""
    if target_info.cocotb_module and target_info.toplevel_lang == "vhdl":
        raise ValueError(
            f"Cocotb does not provide a VHPI backend for Synopsys VCS "
            f"(toplevel '{target_info.toplevel}' in '{target_info.core}' has toplevel_lang='vhdl'). "
            "Use a SystemVerilog toplevel for VCS, or run with --tool=xcelium / --tool=modelsim."
        )

    opts = target_info.flow_options
    full64 = [] if opts.get("32bit") else ["-full64"]
    analysis_opts = normalize_option_list(opts.get("analysis_options"))
    vlogan_opts = normalize_option_list(opts.get("vlogan_options"))
    vhdlan_opts = normalize_option_list(opts.get("vhdlan_options"))
    vcs_opts = normalize_option_list(opts.get("vcs_options"))
    run_opts = normalize_option_list(opts.get("run_options"))

    groups: list[tuple[tuple[str, str, str, tuple[tuple[str, Any], ...]], list[str]]] = []
    prev_key: tuple[str, str, str, tuple[tuple[str, Any], ...]] | None = None
    workdirs: list[str] = []
    seen_libs: set[str] = set()

    for src in target_info.sources:
        lib = src.logical_name or "work"
        if lib not in seen_libs:
            seen_libs.add(lib)
            workdirs.append(lib)
        analyzer = "vhdlan" if src.is_vhdl else "vlogan"
        merged_defines = (
            tuple(sorted({**target_info.vlogdefine, **src.defines}.items()))
            if analyzer == "vlogan"
            else ()
        )
        key = (analyzer, src.file_type, lib, merged_defines)
        if key != prev_key:
            groups.append((key, []))
            prev_key = key
        groups[-1][1].append(str(src.path))

    setup_lines = ["WORK > DEFAULT", "DEFAULT : ./work.workdir"]
    plan_dirs: list[str] = ["work.workdir"]
    for lib in workdirs:
        if lib != "work":
            setup_lines.append(f"{lib} : ./{lib}.workdir")
            plan_dirs.append(f"{lib}.workdir")
    for extra_setup in target_info.synopsys_sim_setup:
        setup_lines.append(f"OTHERS = {extra_setup}")

    files: dict[str, str] = {"synopsys_sim.setup": "\n".join(setup_lines) + "\n"}
    commands: list[list[str]] = []

    for idx, ((analyzer, file_type, lib, defines), paths) in enumerate(groups):
        logfile = f"{analyzer}_{lib}_{idx}.log"
        if analyzer == "vhdlan":
            cmd = [
                "vhdlan",
                *full64,
                *_vhdl_std_flag(file_type),
                *analysis_opts,
                *vhdlan_opts,
                "-work",
                lib,
                "-l",
                logfile,
                *paths,
            ]
        else:
            cmd = ["vlogan", *full64]
            if file_type.startswith(SV_FILE_TYPE_PREFIX):
                cmd.append("-sverilog")
            cmd.extend(analysis_opts)
            cmd.extend(vlogan_opts)
            for inc in target_info.incdirs:
                cmd.append(f"+incdir+{inc}")
            for k, v in defines:
                cmd.append(f"+define+{k}={format_scalar(v)}")
            cmd.extend(["-work", lib, "-l", logfile, *paths])
        commands.append(cmd)

    binary_name = str(opts.get("binary_name") or "simv")
    elab_cmd = ["vcs", *full64, "-o", binary_name]

    if target_info.cocotb_module:
        resolved_vpi = get_cocotb_lib_path("vpi", "vcs")
        files["pli.tab"] = "acc+=rw,wn:*\n"
        elab_cmd.extend(
            [
                "-debug_access+all",
                "+vpi",
                "-P",
                "pli.tab",
                "-load",
                resolved_vpi,
                "-LDFLAGS",
                "-Wl,--no-as-needed",
            ]
        )

    if wave_format == "fsdb":
        if "-debug_access+all" not in elab_cmd:
            elab_cmd.append("-debug_access+all")
        elab_cmd.extend(["-kdb", "-fsdb"])
    elif wave_format == "vpd" and "-debug_access+all" not in elab_cmd:
        elab_cmd.append("-debug_access+all")

    params = target_info.all_parameters
    if params:
        param_lines = [
            f"assign {format_scalar(v)} {target_info.toplevel}.{k}"
            for k, v in sorted(params.items())
        ]
        files["parameters.txt"] = "\n".join(param_lines) + "\n"
        elab_cmd.extend(["-parameters", "parameters.txt"])

    elab_cmd.extend(vcs_opts)
    elab_cmd.append(target_info.toplevel)
    commands.append(elab_cmd)

    sim_cmd = [f"./{binary_name}"]
    for k, v in sorted(target_info.plusarg.items()):
        sim_cmd.append(f"+{k}={format_scalar(v, str_quotes='')}")
    if wave_format in ("fsdb", "vpd"):
        tcl_name = "vcs_fsdb.tcl" if wave_format == "fsdb" else "vcs_vpd.tcl"
        wave_tcl = get_wave_script_path(tcl_name, repo_root)
        sim_cmd.extend(["-ucli", "-do", str(wave_tcl)])
    sim_cmd.extend(run_opts)
    commands.append(sim_cmd)

    return SimExecutionPlan(
        files=files,
        commands=commands,
        env_updates={},
        dirs=tuple(plan_dirs),
    )

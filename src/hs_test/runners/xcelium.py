#+FHDR--------------------------------------------------------------------
# Copyright 2025-2026 Hasunosora IC Design Club
# SPDX-License-Identifier: Apache-2.0
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
# http://www.apache.org/licenses/LICENSE-2.0
#-------------------------------------------------------------------------
# FILE NAME: xcelium.py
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
# PURPOSE: Cadence Xcelium (xrun) runner supporting VHDL and mixed-language
#
#-FHDR--------------------------------------------------------------------

from __future__ import annotations

import functools
import subprocess
from pathlib import Path
from typing import Any

from hs_test.paths import get_wave_script_path
from hs_test.runners.common import (
    HdlSource,
    ResolvedSimTarget,
    SimExecutionPlan,
    format_scalar,
    get_cocotb_lib_path,
    normalize_option_list,
)


@functools.lru_cache(maxsize=8)
def xrun_supports_option(real_xrun: str, option_name: str) -> bool:
    """Probe whether the installed xrun recognizes ``option_name``."""
    proc = subprocess.run(
        [real_xrun, "-helpargs", option_name],
        capture_output=True,
        text=True,
        check=False,
    )
    combined = (proc.stdout + proc.stderr).lower()
    return proc.returncode == 0 and "unknown" not in combined


def _vhdl_std_flag(sources: tuple[HdlSource, ...]) -> list[str]:
    vhdl_types = {src.file_type for src in sources if src.is_vhdl}
    if not vhdl_types:
        return []
    if any(ft.endswith("-2008") for ft in vhdl_types):
        return ["-v200x"]
    if any(ft.endswith("-93") for ft in vhdl_types):
        return ["-v93"]
    return ["-v200x"]


def build_plan(
    target_info: ResolvedSimTarget,
    *,
    repo_root: Path,
    wave_format: str | None = None,
    xrun_bin: str | None = None,
) -> SimExecutionPlan:
    """Build Xcelium (xrun) elaboration and run commands."""
    opts = target_info.flow_options
    xrun_f: list[str] = []
    env_updates: dict[str, str] = {}

    if not opts.get("32bit"):
        xrun_f.append("-64bit")
        env_updates["CDS_AUTO_64BIT"] = "all"

    if target_info.has_systemverilog:
        xrun_f.append("-sv")

    xrun_f.extend(_vhdl_std_flag(target_info.sources))

    timescale = opts.get("timescale")
    if timescale:
        xrun_f.extend(["-timescale", str(timescale)])

    for inc in target_info.incdirs:
        xrun_f.append(f"+incdir+{inc}")

    for k, v in sorted(target_info.vlogdefine.items()):
        xrun_f.append(f"+define+{k}={format_scalar(v)}")

    for k, v in sorted(target_info.all_parameters.items()):
        xrun_f.extend(["-gpg", f"{k}=>{format_scalar(v)}"])

    for tcl in target_info.tcl_files:
        xrun_f.extend(["-input", str(tcl)])

    for dpi_lib in target_info.dpi_libraries:
        xrun_f.extend(["-sv_lib", str(dpi_lib)])

    vhpi_extra_flags: list[str] = []
    if target_info.cocotb_module:
        resolved_vpi = get_cocotb_lib_path("vpi", "xcelium")
        xrun_f.extend(["-access", "+rwc"])
        xrun_f.extend(["-loadvpi", f"{resolved_vpi}:vlog_startup_routines_bootstrap"])

        if target_info.has_vhdl:
            resolved_vhpi = get_cocotb_lib_path("vhpi", "xcelium")
            env_updates["GPI_EXTRA"] = f"{resolved_vhpi}:cocotbvhpi_entry_point"
            if xrun_bin and xrun_supports_option(xrun_bin, "NEW_VHPI_PROPAGATE_DELAY"):
                vhpi_extra_flags.append("-NEW_VHPI_PROPAGATE_DELAY")
                xrun_f.append("-NEW_VHPI_PROPAGATE_DELAY")

    if wave_format == "ida":
        xrun_f.extend(["-linedebug", "-lwdgen"])
    elif wave_format == "shm":
        xrun_f.append("-linedebug")

    xrun_f.extend(["-top", target_info.toplevel])
    xrun_f.extend(normalize_option_list(opts.get("xrun_options")))
    xrun_f.extend(normalize_option_list(opts.get("xmvhdl_options")))
    xrun_f.extend(normalize_option_list(opts.get("xmvlog_options")))

    # Group consecutive files by (logical_name, defines) to preserve compilation order
    file_args: list[str] = []
    filegroups: list[tuple[tuple[str, tuple[tuple[str, Any], ...]], list[str]]] = []
    prev_key: tuple[str, tuple[tuple[str, Any], ...]] | None = None
    for src in target_info.sources:
        key = (src.logical_name, tuple(sorted(src.defines.items())))
        if key != prev_key:
            filegroups.append((key, []))
            prev_key = key
        filegroups[-1][1].append(str(src.path))

    for (lib, file_defines), paths in filegroups:
        if lib:
            file_args.extend(["-makelib", lib])
        for k, v in file_defines:
            file_args.extend(["-define", f"{k}={format_scalar(v)}"])
        file_args.extend(paths)
        if lib:
            file_args.append("-endlib")

    elab_cmd = ["xrun", "-elaborate", "-f", "xrun.f"]
    if xrun_bin and xrun_supports_option(xrun_bin, "enable_cmdline_define_redefinition"):
        elab_cmd.append("-enable_cmdline_define_redefinition")
    elab_cmd.extend(file_args)

    run_cmd = ["xrun"]
    if not opts.get("32bit"):
        run_cmd.append("-64bit")
    run_cmd.extend(["-R", *vhpi_extra_flags])
    for k, v in sorted(target_info.plusarg.items()):
        run_cmd.append(f"+{k}={format_scalar(v, str_quotes='')}")
    if wave_format == "ida":
        wave_tcl = get_wave_script_path("xrun_ida.tcl", repo_root)
        run_cmd.extend(["-input", str(wave_tcl)])
    elif wave_format == "shm":
        wave_tcl = get_wave_script_path("xrun_shm.tcl", repo_root)
        run_cmd.extend(["-input", str(wave_tcl)])
    run_cmd.extend(normalize_option_list(opts.get("run_options")))

    return SimExecutionPlan(
        files={"xrun.f": "\n".join(xrun_f) + "\n"},
        commands=[elab_cmd, run_cmd],
        env_updates=env_updates,
    )

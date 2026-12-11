#+FHDR--------------------------------------------------------------------
# Copyright 2025-2026 Hasunosora IC Design Club
# SPDX-License-Identifier: Apache-2.0
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
# http://www.apache.org/licenses/LICENSE-2.0
#-------------------------------------------------------------------------
# FILE NAME: modelsim.py
# AUTHOR:    Onodera Tsusaki
# EMAIL:     apertureelectronic@outlook.com
#-------------------------------------------------------------------------
# RELEASE VERSION: 1.1
# VERSION DESCRIPTION: Normalize paths to forward slashes for Windows ModelSim / Tcl
#-------------------------------------------------------------------------
# RELEASES:
# VERSION    AUTHOR        RELEASE DATE  DESCRIPTION
# 1.0        O. Tsusaki    2026/12/11    First Edition
# 1.1        O. Tsusaki    2026/12/11    Convert backslash paths to POSIX slashes for Tcl/ModelSim
#-------------------------------------------------------------------------
# PURPOSE: Siemens ModelSim / Questa runner supporting SystemVerilog,
#          VHDL, and mixed-language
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


def _as_tcl_path(path: Path | str) -> str:
    """Convert filesystem paths to forward slashes so ModelSim / Tcl never treats '\\' as an escape."""
    return str(path).replace("\\", "/")


def _vhdl_std_flag(file_type: str) -> list[str]:
    if file_type.endswith("-2008"):
        return ["-2008"]
    if file_type.endswith("-93"):
        return ["-93"]
    if file_type.endswith("-87"):
        return ["-87"]
    return ["-2008"]


def build_plan(
    target_info: ResolvedSimTarget,
    *,
    repo_root: Path,
    wave_format: str | None = None,
) -> SimExecutionPlan:
    """Build ModelSim / Questa compilation and vsim batch commands."""
    opts = target_info.flow_options
    vcom_opts = normalize_option_list(opts.get("vcom_options"))
    vlog_opts = normalize_option_list(opts.get("vlog_options"))
    vsim_opts = normalize_option_list(opts.get("vsim_options"))
    run_opts = normalize_option_list(opts.get("run_options"))

    commands: list[list[str]] = []
    env_updates: dict[str, str] = {}
    seen_libs: set[str] = set()

    groups: list[tuple[tuple[str, str, str, tuple[tuple[str, Any], ...]], list[str]]] = []
    prev_key: tuple[str, str, str, tuple[tuple[str, Any], ...]] | None = None

    for src in target_info.sources:
        lib = src.logical_name or "work"
        if lib not in seen_libs:
            seen_libs.add(lib)
            commands.append(["vlib", lib])
        compiler = "vcom" if src.is_vhdl else "vlog"
        merged_defines = (
            tuple(sorted({**target_info.vlogdefine, **src.defines}.items()))
            if compiler == "vlog"
            else ()
        )
        key = (compiler, src.file_type, lib, merged_defines)
        if key != prev_key:
            groups.append((key, []))
            prev_key = key
        groups[-1][1].append(_as_tcl_path(src.path))

    for (compiler, file_type, lib, defines), paths in groups:
        if compiler == "vcom":
            cmd = [
                "vcom",
                "-quiet",
                *_vhdl_std_flag(file_type),
                "-work",
                lib,
                *vcom_opts,
                *paths,
            ]
        else:
            cmd = ["vlog", "-quiet"]
            if file_type.startswith(SV_FILE_TYPE_PREFIX):
                cmd.append("-sv")
            cmd.extend(["-work", lib])
            for inc in target_info.incdirs:
                cmd.append(f"+incdir+{_as_tcl_path(inc)}")
            for k, v in defines:
                cmd.append(f"+define+{k}={format_scalar(v)}")
            cmd.extend(vlog_opts)
            cmd.extend(paths)
        commands.append(cmd)

    vsim_cmd: list[str] = ["vsim", "-c", "-onfinish", "exit"]

    gpi_if = str(opts.get("gpi_interface", "fli")).strip().lower()
    if gpi_if not in ("fli", "vhpi"):
        raise ValueError(
            f"Unsupported ModelSim flow_options.gpi_interface '{gpi_if}' (expected 'fli' or 'vhpi')"
        )

    if target_info.cocotb_module:
        if target_info.toplevel_lang == "vhdl":
            if gpi_if == "vhpi":
                resolved_vhpi = _as_tcl_path(get_cocotb_lib_path("vhpi", "questa"))
                vsim_cmd.append("-voptargs=-access=rw+/.")
                vsim_cmd.extend(
                    ["-foreign", f"vhpi_startup_routines_bootstrap {resolved_vhpi}"]
                )
            else:
                resolved_fli = _as_tcl_path(get_cocotb_lib_path("fli", "questa"))
                vsim_cmd.extend(["-foreign", f"cocotb_init {resolved_fli}"])
            if target_info.has_verilog:
                resolved_vpi = _as_tcl_path(get_cocotb_lib_path("vpi", "questa"))
                env_updates["GPI_EXTRA"] = f"{resolved_vpi}:cocotbvpi_entry_point"
        else:
            resolved_vpi = _as_tcl_path(get_cocotb_lib_path("vpi", "questa"))
            vsim_cmd.extend(["-pli", resolved_vpi])
            if target_info.has_vhdl:
                if gpi_if == "vhpi":
                    resolved_vhpi = _as_tcl_path(get_cocotb_lib_path("vhpi", "questa"))
                    env_updates["GPI_EXTRA"] = f"{resolved_vhpi}:cocotbvhpi_entry_point"
                else:
                    resolved_fli = _as_tcl_path(get_cocotb_lib_path("fli", "questa"))
                    env_updates["GPI_EXTRA"] = f"{resolved_fli}:cocotbfli_entry_point"

    if wave_format == "wlf":
        if not any(arg.startswith("-voptargs=") for arg in vsim_cmd):
            vsim_cmd.append("-voptargs=+acc")
        vsim_cmd.extend(["-wlf", "waves.wlf"])

    vsim_cmd.extend(vsim_opts)
    for k, v in sorted(target_info.all_parameters.items()):
        vsim_cmd.append(f"-g{k}={format_scalar(v, str_quotes='')}")
    for k, v in sorted(target_info.plusarg.items()):
        vsim_cmd.append(f"+{k}={format_scalar(v, str_quotes='')}")
    vsim_cmd.extend(run_opts)
    vsim_cmd.append(f"{target_info.toplevel_library}.{target_info.toplevel}")

    if wave_format == "wlf":
        wave_tcl = _as_tcl_path(get_wave_script_path("modelsim_wlf.tcl", repo_root))
        vsim_cmd.extend(["-do", f"do {{{wave_tcl}}}"])
    else:
        vsim_cmd.extend(["-do", "run -all; quit"])

    commands.append(vsim_cmd)
    return SimExecutionPlan(files={}, commands=commands, env_updates=env_updates)

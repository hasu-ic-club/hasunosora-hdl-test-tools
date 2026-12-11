#+FHDR--------------------------------------------------------------------
# Copyright 2025-2026 Hasunosora IC Design Club
# SPDX-License-Identifier: Apache-2.0
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
# http://www.apache.org/licenses/LICENSE-2.0
#-------------------------------------------------------------------------
# FILE NAME: common.py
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
# PURPOSE: Shared FuseSoC metadata resolution, data types, and execution
#          helpers for simulator runners
#
#-FHDR--------------------------------------------------------------------

from __future__ import annotations

import functools
import os
import shlex
import shutil
import subprocess
import sys
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fusesoc.config import Config
from fusesoc.coremanager import CoreManager
from fusesoc.librarymanager import Library
from fusesoc.vlnv import Vlnv

from hs_test.paths import ENV_REPO_ROOT, get_fusesoc_conf

# Simulator identifiers handled by hs_test.runners
SUPPORTED_SIMULATORS: tuple[str, ...] = ("xcelium", "vcs", "modelsim", "questa")
MODELSIM_TOOLS: frozenset[str] = frozenset({"modelsim", "questa"})

# FuseSoC HDL file_type prefixes
VHDL_FILE_TYPE_PREFIX = "vhdlSource"
VERILOG_FILE_TYPE_PREFIX = "verilogSource"
SV_FILE_TYPE_PREFIX = "systemVerilogSource"
VERILOG_FILE_TYPE_PREFIXES: tuple[str, ...] = (VERILOG_FILE_TYPE_PREFIX, SV_FILE_TYPE_PREFIX)
HDL_FILE_TYPE_PREFIXES: tuple[str, ...] = (
    VHDL_FILE_TYPE_PREFIX,
    VERILOG_FILE_TYPE_PREFIX,
    SV_FILE_TYPE_PREFIX,
)

# Parameter type groups recognized from FuseSoC CAPI=2 cores
_VALID_PARAM_TYPES: frozenset[str] = frozenset({"vlogparam", "generic", "vlogdefine", "plusarg"})


@dataclass(frozen=True)
class HdlSource:
    """A single resolved HDL source file from a FuseSoC core graph."""

    path: Path
    file_type: str
    logical_name: str = ""
    defines: dict[str, Any] = field(default_factory=dict)

    @property
    def is_vhdl(self) -> bool:
        return self.file_type.startswith(VHDL_FILE_TYPE_PREFIX)

    @property
    def is_verilog(self) -> bool:
        return self.file_type.startswith(VERILOG_FILE_TYPE_PREFIXES)

    @property
    def is_systemverilog(self) -> bool:
        return self.file_type.startswith(SV_FILE_TYPE_PREFIX)


@dataclass(frozen=True)
class ResolvedSimTarget:
    """Resolved FuseSoC simulation target metadata."""

    core: str
    target: str
    toplevel: str
    toplevel_lang: str
    toplevel_library: str
    sources: tuple[HdlSource, ...]
    incdirs: tuple[Path, ...]
    tcl_files: tuple[Path, ...]
    dpi_libraries: tuple[Path, ...]
    synopsys_sim_setup: tuple[Path, ...]
    vlogdefine: dict[str, Any]
    vlogparam: dict[str, Any]
    generic: dict[str, Any]
    plusarg: dict[str, Any]
    cocotb_module: str | None
    flow_options: dict[str, Any]

    @property
    def has_vhdl(self) -> bool:
        return any(src.is_vhdl for src in self.sources)

    @property
    def has_verilog(self) -> bool:
        return any(src.is_verilog for src in self.sources)

    @property
    def has_systemverilog(self) -> bool:
        return any(src.is_systemverilog for src in self.sources)

    @property
    def all_parameters(self) -> dict[str, Any]:
        return {**self.vlogparam, **self.generic}


@dataclass(frozen=True)
class SimExecutionPlan:
    """Generated config files, directories, commands, and env updates for a sim run."""

    files: dict[str, str]
    commands: list[list[str]]
    env_updates: dict[str, str]
    dirs: tuple[str, ...] = ()


@dataclass(frozen=True)
class SimExecutionResult:
    """Captured result from executing a simulation plan."""

    command_display: str
    returncode: int
    stdout: str
    stderr: str


def venv_bin_dir() -> Path:
    # Avoid Path.resolve() because venv python binaries are symlinks to the base interpreter
    return Path(sys.executable).parent


def resolve_venv_tool(name: str) -> str | None:
    """Locate a CLI tool in the active Python environment first, then on PATH."""
    return shutil.which(name, path=str(venv_bin_dir())) or shutil.which(name)


def run_cocotb_config(*args: str) -> str:
    """Invoke ``cocotb-config`` from the active Python environment."""
    cocotb_cfg = resolve_venv_tool("cocotb-config")
    if cocotb_cfg is None:
        raise RuntimeError("cocotb-config executable not found in active Python environment")
    proc = subprocess.run(
        [cocotb_cfg, *args],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        detail = (proc.stderr or proc.stdout).strip()
        raise RuntimeError(f"cocotb-config {' '.join(args)} failed: {detail}")
    return proc.stdout.strip()


def get_cocotb_lib_path(interface: str, simulator: str) -> str:
    """Return the Cocotb GPI library path for ``(interface, simulator)``."""
    return run_cocotb_config("--lib-name-path", interface, simulator)


def format_scalar(value: Any, *, str_quotes: str = '"') -> str:
    """Format a Python scalar for HDL tool CLI/config files."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    return f"{str_quotes}{value}{str_quotes}"


def normalize_option_list(raw: Any) -> list[str]:
    """Normalize a FuseSoC flow_options entry into a list of CLI tokens."""
    if raw is None:
        return []
    if isinstance(raw, str):
        return shlex.split(raw)
    if isinstance(raw, (list, tuple)):
        return [str(item) for item in raw]
    return [str(raw)]


@functools.lru_cache(maxsize=8)
def build_core_manager(repo_root: Path) -> CoreManager:
    """Build a FuseSoC CoreManager from ``fusesoc.conf``."""
    cfg = Config(path=str(get_fusesoc_conf(repo_root)), create_if_missing=False)
    cm = CoreManager(cfg)
    for lib in cfg.libraries:
        loc_path = Path(lib.location)
        if not loc_path.is_absolute():
            loc_path = (repo_root / loc_path).resolve()
            lib = Library(lib.name, str(loc_path))
        cm.add_library(lib, [])
    return cm


def _resolve_toplevel_lang(
    core: str,
    target: str,
    sources: list[HdlSource],
    flow_options: Mapping[str, Any],
) -> str:
    """Resolve ``toplevel_lang`` ('vhdl' or 'verilog') from FuseSoC metadata."""
    explicit = flow_options.get("toplevel_lang")
    if explicit:
        norm = str(explicit).strip().lower()
        if norm == "vhdl":
            return "vhdl"
        if norm in ("verilog", "systemverilog", "sv"):
            return "verilog"
        raise ValueError(
            f"Unsupported flow_options.toplevel_lang '{explicit}' (expected 'vhdl' or 'verilog')"
        )

    has_vhdl = any(src.is_vhdl for src in sources)
    has_vlog = any(src.is_verilog for src in sources)
    if has_vhdl and not has_vlog:
        return "vhdl"
    if has_vlog and not has_vhdl:
        return "verilog"
    if has_vhdl and has_vlog:
        raise ValueError(
            f"Mixed-language target '{target}' in core '{core}' must explicitly set "
            "flow_options.toplevel_lang ('verilog' or 'vhdl')."
        )
    return "verilog"


def _resolve_toplevel_library(flow_options: Mapping[str, Any]) -> str:
    raw = flow_options.get("toplevel_library")
    return str(raw).strip() if raw and str(raw).strip() else "work"


def resolve_sim_target(
    core: str,
    *,
    target: str = "sim",
    tool: str = "xcelium",
    params: Mapping[str, Any] | None = None,
    repo_root: Path,
) -> ResolvedSimTarget:
    """Resolve HDL sources, parameters, and flow options for a FuseSoC simulation target."""
    cm = build_core_manager(repo_root)

    base_flags: dict[str, Any] = {
        "target": target,
        "tool": tool,
        f"tool_{tool}": True,
        "is_toplevel": True,
    }
    deps = cm.get_depends(Vlnv(core), base_flags)
    target_core = deps[-1]

    raw_top = target_core.get_toplevel(base_flags)
    toplevel = raw_top.strip() if isinstance(raw_top, str) else ""
    if not toplevel:
        raise ValueError(f"FuseSoC target '{target}' of core '{core}' does not define a toplevel")

    flow_options: dict[str, Any] = dict(target_core.get_flow_options(base_flags) or {})

    sources: list[HdlSource] = []
    incdirs: list[Path] = []
    tcl_files: list[Path] = []
    dpi_libraries: list[Path] = []
    synopsys_sim_setup: list[Path] = []
    seen_sources: set[tuple[Path, str]] = set()
    seen_incdirs: set[Path] = set()
    param_defs: dict[str, dict[str, Any]] = {}

    for dep in deps:
        is_self = dep.name == target_core.name
        dep_flags = {**base_flags, "is_toplevel": is_self}

        for pname, pspec in (dep.get_parameters(dep_flags) or {}).items():
            param_defs[pname] = dict(pspec or {})

        for entry in dep.get_files(dep_flags):
            tags = entry.get("tags", ["simulation"])
            if "simulation" not in tags:
                continue
            file_type = str(entry.get("file_type", ""))
            file_path = (Path(dep.core_root) / entry["name"]).resolve()

            if file_type.startswith(HDL_FILE_TYPE_PREFIXES):
                if entry.get("is_include_file", False):
                    if file_path.parent not in seen_incdirs:
                        seen_incdirs.add(file_path.parent)
                        incdirs.append(file_path.parent)
                else:
                    logical_name = str(entry.get("logical_name", "") or "")
                    key = (file_path, logical_name)
                    if key not in seen_sources:
                        seen_sources.add(key)
                        sources.append(
                            HdlSource(
                                path=file_path,
                                file_type=file_type,
                                logical_name=logical_name,
                                defines=dict(entry.get("define") or {}),
                            )
                        )
            elif file_type == "tclSource":
                tcl_files.append(file_path)
            elif file_type == "dpiLibrary":
                dpi_libraries.append(file_path)
            elif file_type == "synopsys_sim_setup":
                synopsys_sim_setup.append(file_path)

    toplevel_lang = _resolve_toplevel_lang(core, target, sources, flow_options)
    toplevel_library = _resolve_toplevel_library(flow_options)

    vlogdefine: dict[str, Any] = {}
    vlogparam: dict[str, Any] = {}
    generic: dict[str, Any] = {}
    plusarg: dict[str, Any] = {}
    buckets: dict[str, dict[str, Any]] = {
        "vlogdefine": vlogdefine,
        "vlogparam": vlogparam,
        "generic": generic,
        "plusarg": plusarg,
    }

    for pname, pspec in param_defs.items():
        ptype = str(pspec.get("paramtype", "")).strip()
        if ptype in _VALID_PARAM_TYPES and "default" in pspec:
            buckets[ptype][pname] = pspec["default"]

    default_param_bucket = "generic" if toplevel_lang == "vhdl" else "vlogparam"
    for pname, pval in (params or {}).items():
        spec = param_defs.get(pname, {})
        ptype = str(spec.get("paramtype", "")).strip()
        target_bucket = ptype if ptype in _VALID_PARAM_TYPES else default_param_bucket
        buckets[target_bucket][pname] = pval

    cocotb_module_raw = flow_options.get("cocotb_module")
    cocotb_module = str(cocotb_module_raw).strip() if cocotb_module_raw else None

    return ResolvedSimTarget(
        core=core,
        target=target,
        toplevel=toplevel,
        toplevel_lang=toplevel_lang,
        toplevel_library=toplevel_library,
        sources=tuple(sources),
        incdirs=tuple(incdirs),
        tcl_files=tuple(tcl_files),
        dpi_libraries=tuple(dpi_libraries),
        synopsys_sim_setup=tuple(synopsys_sim_setup),
        vlogdefine=vlogdefine,
        vlogparam=vlogparam,
        generic=generic,
        plusarg=plusarg,
        cocotb_module=cocotb_module,
        flow_options=flow_options,
    )


def needs_runner(target_info: ResolvedSimTarget, tool: str) -> bool:
    """Return True when ``tool`` should bypass Edalize and run via ``hs_test.runners``."""
    if tool == "verilator" and target_info.has_vhdl:
        raise ValueError(
            f"Tool 'verilator' does not support VHDL sources in core '{target_info.core}'. "
            "Use --tool=xcelium, --tool=vcs, or --tool=modelsim."
        )
    if tool in MODELSIM_TOOLS:
        return True
    if tool in ("xcelium", "vcs") and (target_info.has_vhdl or bool(target_info.generic)):
        return True
    return False


def _prepare_runtime_env(
    target_info: ResolvedSimTarget,
    *,
    repo_root: Path,
    tb_dir: Path | None,
    extra_env: Mapping[str, str] | None,
    plan_env: Mapping[str, str],
) -> dict[str, str]:
    env = os.environ.copy()
    env[ENV_REPO_ROOT] = str(repo_root)

    venv_bin = str(venv_bin_dir())
    existing_path = env.get("PATH", "")
    env["PATH"] = f"{venv_bin}{os.pathsep}{existing_path}" if existing_path else venv_bin
    if sys.prefix != sys.base_prefix:
        env["VIRTUAL_ENV"] = sys.prefix
    else:
        env.pop("VIRTUAL_ENV", None)

    if target_info.cocotb_module:
        libpy = run_cocotb_config("--libpython")
        pybin = run_cocotb_config("--python-bin")
        libpy_dir = Path(libpy).resolve().parent
        existing_ld = env.get("LD_LIBRARY_PATH", "")
        env["LD_LIBRARY_PATH"] = (
            f"{libpy_dir}{os.pathsep}{existing_ld}" if existing_ld else str(libpy_dir)
        )
        env["LIBPYTHON_LOC"] = libpy
        env["PYGPI_PYTHON_BIN"] = pybin
        env["COCOTB_TEST_MODULES"] = target_info.cocotb_module
        env["MODULE"] = target_info.cocotb_module

    if tb_dir is not None:
        existing_py = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = (
            f"{tb_dir}{os.pathsep}{existing_py}" if existing_py else str(tb_dir)
        )

    env.update(plan_env)
    if extra_env:
        env.update(extra_env)
    return env


def execute_plan(
    target_info: ResolvedSimTarget,
    plan: SimExecutionPlan,
    *,
    work_dir: Path,
    repo_root: Path,
    tb_dir: Path | None = None,
    extra_env: Mapping[str, str] | None = None,
) -> SimExecutionResult:
    """Write generated files in ``work_dir`` and run commands in sequence."""
    work_dir.mkdir(parents=True, exist_ok=True)
    for rel_dir in plan.dirs:
        (work_dir / rel_dir).mkdir(parents=True, exist_ok=True)

    for rel_name, content in plan.files.items():
        out_path = work_dir / rel_name
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(content, encoding="utf-8")

    env = _prepare_runtime_env(
        target_info,
        repo_root=repo_root,
        tb_dir=tb_dir,
        extra_env=extra_env,
        plan_env=plan.env_updates,
    )

    all_stdout: list[str] = []
    all_stderr: list[str] = []
    executed: list[str] = []

    for cmd in plan.commands:
        executed.append(shlex.join(cmd))
        proc = subprocess.run(
            cmd,
            cwd=work_dir,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.stdout:
            all_stdout.append(proc.stdout)
        if proc.stderr:
            all_stderr.append(proc.stderr)
        if proc.returncode != 0:
            return SimExecutionResult(
                command_display=" && ".join(executed),
                returncode=proc.returncode,
                stdout="\n".join(all_stdout),
                stderr="\n".join(all_stderr),
            )

    return SimExecutionResult(
        command_display=" && ".join(executed),
        returncode=0,
        stdout="\n".join(all_stdout),
        stderr="\n".join(all_stderr),
    )

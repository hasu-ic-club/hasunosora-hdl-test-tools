#+FHDR--------------------------------------------------------------------
# Copyright 2025-2026 Hasunosora IC Design Club
# SPDX-License-Identifier: Apache-2.0
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
# http://www.apache.org/licenses/LICENSE-2.0
#-------------------------------------------------------------------------
# FILE NAME: fusesoc_runner.py
# AUTHOR:    Onodera Tsusaki
# EMAIL:     apertureelectronic@outlook.com
#-------------------------------------------------------------------------
# RELEASE VERSION: 1.2.1
# VERSION DESCRIPTION: Route VHDL and ModelSim/Questa via hs_test.runners
#-------------------------------------------------------------------------
# RELEASES:
# VERSION    AUTHOR        RELEASE DATE  DESCRIPTION
# 1.0        O. Tsusaki    2026/12/08    First Edition
# 1.1        O. Tsusaki    2026/12/10    Decouple host repo paths for standalone package
# 1.2        O. Tsusaki    2026/12/11    Route VHDL and ModelSim/Questa via hs_test.runners
# 1.2.1      O. Tsusaki    2026/12/11    Add lagecy (non-Cocotb) simulation result support
#                                        Add pass_pattern/fail_pattern for simulators
#                                        who doesn't return non-0 value when failed
#-------------------------------------------------------------------------
# PURPOSE: Multi-simulator FuseSoC / Edalize / Cocotb simulation runner
#
#-FHDR--------------------------------------------------------------------

from __future__ import annotations

import hashlib
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import warnings
import xml.etree.ElementTree as ET
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from hs_test.runners import needs_runner, resolve_sim_target, run_sim
from hs_test.runners.common import resolve_venv_tool, venv_bin_dir
from hs_test.runners.xcelium import xrun_supports_option
from hs_test.paths import (
    ENV_REPO_ROOT,
    get_build_root,
    get_fusesoc_conf,
    get_repo_root,
    get_wave_script_path,
)

# Relative wrapper cache directory under the active build root
TOOL_WRAPPER_SUBDIR = ".tool_wrappers"

# Supported waveform formats per simulator backend (first entry is preferred default)
SUPPORTED_WAVE_FORMATS: dict[str, tuple[str, ...]] = {
    "verilator": ("vcd", "fst"),
    "xcelium": ("ida", "shm"),
    "vcs": ("fsdb", "vpd"),
    "modelsim": ("wlf",),
    "questa": ("wlf",),
}
ALL_WAVE_FORMATS: tuple[str, ...] = ("auto", "vcd", "fst", "ida", "shm", "fsdb", "vpd", "wlf")

# Build directory naming and error-reporting limits
MAX_PARAM_SIG_LEN = 64
PARAM_SIG_PREFIX_LEN = 48
PARAM_SIG_HASH_LEN = 10
ERROR_LOG_TAIL_CHARS = 4000


def resolve_wave_format(
    tool: str,
    wave_format: str = "auto",
    *,
    waves: bool = False,
    env: Mapping[str, str] | None = None,
) -> str | None:
    """Resolve the active waveform format for ``tool``, or ``None`` when disabled.

    Passing an explicit ``wave_format`` other than ``'auto'`` enables waveforms
    even when ``waves=False``.
    """
    fmt = wave_format.strip().lower()
    if fmt not in ALL_WAVE_FORMATS:
        valid = ", ".join(ALL_WAVE_FORMATS)
        raise ValueError(f"Unsupported --wave-format '{wave_format}' (choose from: {valid})")
    if not waves and fmt == "auto":
        return None

    supported = SUPPORTED_WAVE_FORMATS.get(tool)
    if supported is None:
        warnings.warn(
            f"--waves is not implemented for tool '{tool}' (ignored)",
            UserWarning,
            stacklevel=2,
        )
        return None

    cur_env = os.environ if env is None else env
    if fmt == "auto":
        if tool == "verilator":
            return "vcd"
        if tool == "xcelium":
            return "ida" if cur_env.get("INDAGO_ROOT") else "shm"
        if tool == "vcs":
            has_verdi = cur_env.get("VERDI_HOME") or cur_env.get("NOVAS_HOME")
            return "fsdb" if has_verdi else "vpd"
        if tool in ("modelsim", "questa"):
            return "wlf"

    if fmt not in supported:
        allowed = ", ".join(supported)
        raise ValueError(
            f"Wave format '{fmt}' is not supported for tool '{tool}' (supported: {allowed})"
        )
    return fmt


def _get_cocotb_config(flag: str) -> str | None:
    cocotb_cfg = resolve_venv_tool("cocotb-config")
    if cocotb_cfg is None:
        return None

    proc = subprocess.run(
        [cocotb_cfg, flag],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return None
    value = proc.stdout.strip()
    return value or None


def _write_wrapper(
    wrapper_root: Path,
    tool_name: str,
    exe_name: str,
    content: str,
) -> Path:
    wrapper_dir = wrapper_root / tool_name
    wrapper_dir.mkdir(parents=True, exist_ok=True)
    wrapper_script = wrapper_dir / exe_name
    if wrapper_script.exists() and wrapper_script.read_bytes() == content.encode("utf-8"):
        return wrapper_dir

    # Write atomically via temp file + rename so concurrent pytest workers never
    # observe a truncated script or hit ETXTBSY while exec'ing the wrapper.
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=wrapper_dir,
            prefix=f".{exe_name}.",
            delete=False,
        ) as handle:
            handle.write(content.encode("utf-8"))
            tmp_path = Path(handle.name)
        if os.name != "nt":
            exec_bits = stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH
            tmp_path.chmod(tmp_path.stat().st_mode | exec_bits)
        os.replace(tmp_path, wrapper_script)
    except Exception:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
        raise
    return wrapper_dir


def _strip_wrapper_dirs_from_path(raw_path: str, wrapper_root: Path) -> str:
    """Remove any entries inside ``wrapper_root`` so wrappers never resolve to themselves."""
    resolved_root = wrapper_root.resolve()
    cleaned: list[str] = []
    for entry in raw_path.split(os.pathsep):
        if not entry:
            continue
        try:
            resolved = Path(entry).resolve()
        except OSError:
            cleaned.append(entry)
            continue
        if resolved == resolved_root or resolved_root in resolved.parents:
            continue
        cleaned.append(entry)
    return os.pathsep.join(cleaned)


def _ensure_tool_wrapper(
    wrapper_root: Path,
    tool_name: str,
    exe_name: str,
    real_bin: str,
    env_var: str,
) -> Path:
    """Create a cross-platform wrapper appending extra flags from ``env_var`` without
    overwriting flow_options defined in .core files.

    Emits a ``.cmd`` batch wrapper on Windows and a pure POSIX ``/bin/sh`` script
    elsewhere (no bash dependency).
    """
    if os.name == "nt":
        content = f'@echo off\r\n"{real_bin}" %* %{env_var}%\r\n'
        return _write_wrapper(wrapper_root, tool_name, f"{exe_name}.cmd", content)

    # Disable pathname globbing (set -f) so unquoted word-splitting of extra flags is safe.
    content = (
        "#!/bin/sh\n"
        "set -f\n"
        f'exec {shlex.quote(real_bin)} "$@" ${{{env_var}:-}}\n'
    )
    return _write_wrapper(wrapper_root, tool_name, exe_name, content)


def _ensure_xrun_wrapper(wrapper_root: Path, real_xrun: str) -> Path:
    """Create a Linux-only xrun wrapper for compat flag handling and waveform hooks.

    Supports:
    - Stripping -enable_cmdline_define_redefinition when HS_XRUN_STRIP_REDEF=1
      (workaround for upstream olofk/edalize#532 on older Xcelium such as 22.09).
    - Rewriting -defparam <top>.<K>=<V> inside -f files to -gpg "<K>=><V>" when
      HS_XRUN_REWRITE_DEFPARAM=1 (avoids xmelab 22.09 segfault on SV type params).
    - Appending elaboration flags from HS_XRUN_ELAB_EXTRA during -elaborate.
    - Passing -input "$HS_XRUN_WAVE_TCL" during -R simulation runs.
    """
    content = (
        "#!/usr/bin/env bash\n"
        "args=()\n"
        "is_elab=0\n"
        "is_run=0\n"
        "expect_f=0\n"
        'for a in "$@"; do\n'
        '  if [[ "$expect_f" == "1" ]]; then\n'
        "    expect_f=0\n"
        '    if [[ "${HS_XRUN_REWRITE_DEFPARAM:-0}" == "1" && -f "$a" ]]; then\n'
        '      rewritten="${a}.gpg"\n'
        "      sed -E 's/^-defparam[[:space:]]+[^.[:space:]]+\\.([^=[:space:]]+)=(.*)$"
        "/-gpg \\1=>\\2/' \"$a\" > \"$rewritten\"\n"
        '      args+=("$rewritten")\n'
        "      continue\n"
        "    fi\n"
        "  fi\n"
        '  if [[ "${HS_XRUN_STRIP_REDEF:-0}" == "1"'
        ' && "$a" == "-enable_cmdline_define_redefinition" ]]; then\n'
        "    continue\n"
        "  fi\n"
        '  [[ "$a" == "-elaborate" ]] && is_elab=1\n'
        '  [[ "$a" == "-R" ]] && is_run=1\n'
        '  [[ "$a" == "-f" ]] && expect_f=1\n'
        '  args+=("$a")\n'
        "done\n"
        'if [[ "$is_elab" == "1" && -n "${HS_XRUN_ELAB_EXTRA:-}" ]]; then\n'
        '  read -r -a elab_extra <<< "${HS_XRUN_ELAB_EXTRA}"\n'
        '  args+=("${elab_extra[@]}")\n'
        "fi\n"
        'if [[ "$is_run" == "1" && -n "${HS_XRUN_WAVE_TCL:-}" ]]; then\n'
        '  args+=("-input" "${HS_XRUN_WAVE_TCL}")\n'
        "fi\n"
        f'exec {shlex.quote(real_xrun)} "${{args[@]}}"\n'
    )
    return _write_wrapper(wrapper_root, "xcelium", "xrun", content)


def _build_env(
    tool: str,
    *,
    repo_root: Path,
    wrapper_root: Path,
    tb_dir: Path | None = None,
    extra_env: dict[str, str] | None = None,
    wave_format: str | None = None,
) -> dict[str, str]:
    env = os.environ.copy()
    for var in (
        "HS_VERILATOR_EXTRA",
        "HS_XRUN_STRIP_REDEF",
        "HS_XRUN_REWRITE_DEFPARAM",
        "HS_XRUN_ELAB_EXTRA",
        "HS_XRUN_WAVE_TCL",
        "HS_VCS_ELAB_EXTRA",
    ):
        env.pop(var, None)

    env[ENV_REPO_ROOT] = str(repo_root)

    # Prepend the active virtualenv bin directory and align VIRTUAL_ENV so Edalize
    # and Cocotb's embedded Python always resolve the same interpreter/environment.
    path_entries: list[str] = [str(venv_bin_dir())]
    if sys.prefix != sys.base_prefix:
        env["VIRTUAL_ENV"] = sys.prefix
    else:
        env.pop("VIRTUAL_ENV", None)
    raw_path = _strip_wrapper_dirs_from_path(env.get("PATH", ""), wrapper_root)

    if tool == "xcelium":
        # Expose the active Python shared library and interpreter paths before
        # elaboration because xrun loads the Cocotb VPI library during both
        # elaboration and simulation, whereas Edalize sets these only for run().
        libpy = _get_cocotb_config("--libpython")
        if libpy is not None:
            libpy_dir = Path(libpy).resolve().parent
            existing_ld = env.get("LD_LIBRARY_PATH", "")
            env["LD_LIBRARY_PATH"] = (
                f"{libpy_dir}{os.pathsep}{existing_ld}" if existing_ld else str(libpy_dir)
            )
            env.setdefault("LIBPYTHON_LOC", libpy)

        pybin = _get_cocotb_config("--python-bin")
        if pybin is not None:
            env.setdefault("PYGPI_PYTHON_BIN", pybin)

        # Resolve the real xrun before modifying PATH so the wrapper never execs itself
        real_xrun = shutil.which("xrun", path=raw_path)
        strip_redef = bool(
            real_xrun and not xrun_supports_option(real_xrun, "enable_cmdline_define_redefinition")
        )

        if real_xrun and (strip_redef or wave_format is not None):
            wrapper_dir = _ensure_xrun_wrapper(wrapper_root, real_xrun)
            path_entries.insert(0, str(wrapper_dir))
            env["HS_XRUN_STRIP_REDEF"] = "1" if strip_redef else "0"
            env["HS_XRUN_REWRITE_DEFPARAM"] = "1" if strip_redef else "0"

            # Append -linedebug -lwdgen for waveform generation,
            # and pass the waveform TCL script to xrun.
            if wave_format == "ida":
                env["HS_XRUN_ELAB_EXTRA"] = "-linedebug -lwdgen"
                env["HS_XRUN_WAVE_TCL"] = str(get_wave_script_path("xrun_ida.tcl", repo_root))
            elif wave_format == "shm":
                env["HS_XRUN_ELAB_EXTRA"] = "-linedebug"
                env["HS_XRUN_WAVE_TCL"] = str(get_wave_script_path("xrun_shm.tcl", repo_root))
    elif tool == "verilator" and wave_format is not None:
        real_verilator = shutil.which("verilator", path=raw_path)
        if real_verilator:
            wrapper_dir = _ensure_tool_wrapper(
                wrapper_root, "verilator", "verilator", real_verilator, "HS_VERILATOR_EXTRA"
            )
            path_entries.insert(0, str(wrapper_dir))

            # Append --trace and --trace-fst for waveform generation
            trace_flag = "--trace-fst" if wave_format == "fst" else "--trace"
            env["HS_VERILATOR_EXTRA"] = f"{trace_flag} --trace-structs"
    elif tool == "vcs" and wave_format is not None:
        real_vcs = shutil.which("vcs", path=raw_path)
        if real_vcs:
            wrapper_dir = _ensure_tool_wrapper(
                wrapper_root, "vcs", "vcs", real_vcs, "HS_VCS_ELAB_EXTRA"
            )
            path_entries.insert(0, str(wrapper_dir))

            # Append -kdb, -debug_access, etc. for waveform generation
            if wave_format == "fsdb":
                env["HS_VCS_ELAB_EXTRA"] = "-kdb -debug_access+all -fsdb"
            elif wave_format == "vpd":
                env["HS_VCS_ELAB_EXTRA"] = "-debug_access+all"

    env["PATH"] = os.pathsep.join(path_entries + ([raw_path] if raw_path else []))

    if tb_dir is not None:
        existing_py = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = (
            f"{tb_dir}{os.pathsep}{existing_py}" if existing_py else str(tb_dir)
        )

    if extra_env:
        env.update(extra_env)
    return env


def _parse_cocotb_results(xml_path: Path) -> tuple[int, list[str]]:
    """Parse Cocotb JUnit XML output and return (passed_count, failed_descriptions)."""
    try:
        root = ET.parse(xml_path).getroot()
    except ET.ParseError as exc:
        return 0, [f"Malformed results.xml ({xml_path}): {exc}"]
    passed = 0
    failed: list[str] = []

    for tc in root.iter("testcase"):
        name = tc.attrib.get("name", "<unknown>")
        classname = tc.attrib.get("classname", "")
        full_name = f"{classname}.{name}" if classname else name
        failure = tc.find("failure")
        error = tc.find("error")
        if failure is not None or error is not None:
            detail = (failure if failure is not None else error).attrib.get("message", "")
            failed.append(f"{full_name}: {detail}" if detail else full_name)
        else:
            passed += 1
    return passed, failed


def _find_results_xml(build_root: Path) -> Path | None:
    candidates = sorted(
        build_root.rglob("results.xml"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    return candidates[0] if candidates else None


def _derive_build_root(
    base_build_root: Path,
    core: str,
    target: str,
    tool: str,
    params: dict[str, Any],
    *,
    wave_format: str | None = None,
) -> Path:
    # Isolate build directories per (core, target, tool, params, wave_format) so
    # parameter sweeps and waveform formats never clobber compiled artifacts.
    param_items = sorted((str(k), str(v)) for k, v in params.items())
    param_sig = "_".join(f"{k}={v}" for k, v in param_items) if param_items else "default"
    if len(param_sig) > MAX_PARAM_SIG_LEN:
        digest = hashlib.sha1(param_sig.encode("utf-8")).hexdigest()[:PARAM_SIG_HASH_LEN]
        param_sig = f"{param_sig[:PARAM_SIG_PREFIX_LEN]}_{digest}"
    wave_tag = f"__waves_{wave_format}" if wave_format else ""
    raw_tag = f"{core}__{target}__{tool}__{param_sig}{wave_tag}"
    run_tag = re.sub(r"[^A-Za-z0-9._-]+", "_", raw_tag).strip("_")
    return base_build_root / run_tag


def run_fusesoc_sim(
    core: str,
    *,
    target: str = "sim",
    tool: str = "verilator",
    params: dict[str, Any] | None = None,
    waves: bool = False,
    wave_format: str = "auto",
    tb_dir: Path | None = None,
    extra_env: dict[str, str] | None = None,
    repo_root: Path | None = None,
) -> None:
    """Build and run a FuseSoC Cocotb simulation target, raising on failure."""
    params = params or {}
    resolved_repo = get_repo_root() if repo_root is None else repo_root.resolve()
    base_build_root = get_build_root(resolved_repo)
    wrapper_root = base_build_root / TOOL_WRAPPER_SUBDIR
    fusesoc_conf = get_fusesoc_conf(resolved_repo)

    fusesoc_bin = resolve_venv_tool("fusesoc") or str(venv_bin_dir() / "fusesoc")
    active_wave_fmt = resolve_wave_format(tool, wave_format, waves=waves)
    build_root = _derive_build_root(
        base_build_root, core, target, tool, params, wave_format=active_wave_fmt
    )

    # Clear stale results.xml before running so a failed build cannot pick up a previous report
    if build_root.exists():
        for old_xml in build_root.rglob("results.xml"):
            old_xml.unlink(missing_ok=True)

    target_info = resolve_sim_target(
        core,
        target=target,
        tool=tool,
        params=params,
        repo_root=resolved_repo,
    )

    if needs_runner(target_info, tool):
        # Use a custom runner for VHDL, mixed-language cores, or toolchains
        # not supported by Edalize Flow API.
        run_res = run_sim(
            target_info,
            tool=tool,
            build_root=build_root,
            wave_format=active_wave_fmt,
            tb_dir=tb_dir,
            extra_env=extra_env,
            repo_root=resolved_repo,
        )
        cmd_display = run_res.command_display
        returncode = run_res.returncode
        stdout = run_res.stdout
        stderr = run_res.stderr
    else:
        # Otherwise, use the standard Edalize flow.
        # Keep --tool after the core VLNV so it overrides flow_options.tool.
        cmd: list[str] = [
            fusesoc_bin,
            f"--config={fusesoc_conf}",
            "run",
            f"--target={target}",
            f"--flag=tool_{tool}",
            f"--build-root={build_root}",
            core,
            f"--tool={tool}",
        ]
        for key, val in sorted(params.items()):
            cmd.append(f"--{key}={val}")

        # Pass runtime-only waveform triggers via --run_options; compile/elaboration
        # flags are appended via tool wrappers so .core flow_options are never overwritten.
        if active_wave_fmt is not None:
            if tool == "verilator":
                cmd.append("--run_options=--trace")
            elif tool == "vcs":
                tcl_name = "vcs_fsdb.tcl" if active_wave_fmt == "fsdb" else "vcs_vpd.tcl"
                tcl_quoted = shlex.quote(str(get_wave_script_path(tcl_name, resolved_repo)))
                cmd.append(f"--run_options=-ucli -do {tcl_quoted}")

        # Execute simulation
        proc = subprocess.run(
            cmd,
            cwd=resolved_repo,
            env=_build_env(
                tool,
                repo_root=resolved_repo,
                wrapper_root=wrapper_root,
                tb_dir=tb_dir,
                extra_env=extra_env,
                wave_format=active_wave_fmt,
            ),
            capture_output=True,
            text=True,
            check=False,
        )
        cmd_display = shlex.join(cmd)
        returncode = proc.returncode
        stdout = proc.stdout
        stderr = proc.stderr

    if target_info.cocotb_module:
        # Collect and verify Cocotb test results.
        # Require >= 1 passing test and 0 failures because some simulators exit 0
        # even when Cocotb assertions fail or no tests run.
        xml_path = _find_results_xml(build_root) if build_root.exists() else None
        passed_tests, failed_tests = (
            _parse_cocotb_results(xml_path) if xml_path is not None else (0, [])
        )
        if returncode != 0 or passed_tests <= 0 or failed_tests:
            lines = [
                f"FuseSoC simulation failed for {core} (target={target}, tool={tool})",
                f"Command: {cmd_display}",
                f"Return code: {returncode}",
                f"results.xml: {xml_path}",
                f"Passed: {passed_tests}, Failed: {failed_tests}",
            ]
            if stdout:
                lines.append("--- STDOUT (tail) ---\n" + stdout[-ERROR_LOG_TAIL_CHARS:])
            if stderr:
                lines.append("--- STDERR (tail) ---\n" + stderr[-ERROR_LOG_TAIL_CHARS:])
            raise AssertionError("\n".join(lines))
    else:
        combined_output = f"{stdout}\n{stderr}"
        pass_pattern = target_info.flow_options.get("pass_pattern")
        fail_pattern = target_info.flow_options.get("fail_pattern")
        pattern_errors: list[str] = []
        if pass_pattern and not re.search(str(pass_pattern), combined_output):
            pattern_errors.append(f"pass_pattern not matched: {pass_pattern!r}")
        if fail_pattern and re.search(str(fail_pattern), combined_output):
            pattern_errors.append(f"fail_pattern matched: {fail_pattern!r}")

        if returncode != 0 or pattern_errors:
            lines = [
                f"FuseSoC simulation failed for {core} (target={target}, tool={tool})",
                f"Command: {cmd_display}",
                f"Return code: {returncode}",
            ]
            if pattern_errors:
                lines.append(f"Checks failed: {'; '.join(pattern_errors)}")
            if stdout:
                lines.append("--- STDOUT (tail) ---\n" + stdout[-ERROR_LOG_TAIL_CHARS:])
            if stderr:
                lines.append("--- STDERR (tail) ---\n" + stderr[-ERROR_LOG_TAIL_CHARS:])
            raise AssertionError("\n".join(lines))

#+FHDR--------------------------------------------------------------------
# Copyright 2025-2026 Hasunosora IC Design Club
# SPDX-License-Identifier: Apache-2.0
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
# http://www.apache.org/licenses/LICENSE-2.0
#-------------------------------------------------------------------------
# FILE NAME: synplify.py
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
# PURPOSE: Minimal Edalize legacy-tool backend plugin for Synopsys Synplify
#
#-FHDR--------------------------------------------------------------------

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from typing import Any

from edalize.edatool import Edatool
from edalize.utils import get_file_type

logger = logging.getLogger(__name__)

# Edalize legacy tool documentation API version
EDALIZE_DOC_API_VER = 0

# Default Synplify invocation and project structure settings
DEFAULT_EXECUTABLE = "synplify_pro"
DEFAULT_CLI_OPTIONS: tuple[str, ...] = ("-batch",)
DEFAULT_IMPL_NAME = "rev_1"
DEFAULT_IMPL_TYPE = "fpga"
PROJECT_FILE_SUFFIX = ".prj"
PROJECT_TEMPLATE = "project.prj.j2"

# Synplify option keys derived automatically from EDAM metadata when unset
OPT_INCLUDE_PATH = "include_path"
OPT_PROJECT_REL_INCLUDES = "project_relative_includes"
OPT_TOP_MODULE = "top_module"

# Synplify Tcl serialization tokens
TCL_BOOL_TRUE = "1"
TCL_BOOL_FALSE = "0"
INCLUDE_PATH_SEP = ";"
TCL_SPECIAL_CHARS = frozenset(" \t;${}[]\"\\")

# Edalize base file_type mappings to Synplify `add_file` flags
HDL_FILE_FLAGS: dict[str, tuple[str, ...]] = {
    "verilogSource": ("-verilog",),
    "systemVerilogSource": ("-verilog", "-vlog_std", "sysv"),
    "vhdlSource": ("-vhdl",),
}
CONSTRAINT_FILE_FLAGS: dict[str, tuple[str, ...]] = {
    "SDC": ("-constraint",),
    "sdc": ("-constraint",),
    "fdc": ("-fpga_constraint",),
    "synplifyConstraint": ("-fpga_constraint",),
}
TCL_SOURCE_TYPE = "tclSource"
IGNORED_FILE_TYPES = frozenset({"user"})


def _format_tcl_value(value: Any) -> str:
    """Serialize a Python scalar or sequence into a Synplify Tcl option value."""
    if isinstance(value, bool):
        return TCL_BOOL_TRUE if value else TCL_BOOL_FALSE
    if isinstance(value, (list, tuple)):
        joined = " ".join(str(item) for item in value)
        return f"{{{joined}}}"

    text = str(value)
    if not text:
        return '""'
    if any(ch in TCL_SPECIAL_CHARS for ch in text):
        if text.startswith("{") and text.endswith("}"):
            return text
        if "{" in text or "}" in text:
            escaped = text.replace("\\", "\\\\").replace('"', '\\"')
            return f'"{escaped}"'
        return f"{{{text}}}"
    return text


def _format_file_cmd(file_obj: Any) -> str | None:
    """Convert an Edalize file descriptor into a Synplify `.prj` command."""
    file_type = get_file_type(file_obj)
    if file_type in IGNORED_FILE_TYPES:
        return None
    if file_type == TCL_SOURCE_TYPE:
        return f'source "{file_obj.name}"'
    if file_type in HDL_FILE_FLAGS:
        parts = ["add_file", *HDL_FILE_FLAGS[file_type]]
        if file_obj.logical_name:
            parts.extend(["-lib", file_obj.logical_name])
        parts.append(f'"{file_obj.name}"')
        return " ".join(parts)
    if file_type in CONSTRAINT_FILE_FLAGS:
        parts = ["add_file", *CONSTRAINT_FILE_FLAGS[file_type], f'"{file_obj.name}"']
        return " ".join(parts)

    logger.warning(
        "Skipping unsupported file type '%s' for %s",
        file_obj.file_type,
        file_obj.name,
    )
    return None


def _format_define_expr(
    key: str,
    value: Any,
    value_formatter: Callable[[Any], str],
) -> str:
    """Format a `vlogdefine` pair for `set_option -hdl_define -set`."""
    if value is None or value == "":
        return key
    return f"{key}={value_formatter(value)}"


class Synplify(Edatool):
    """Edalize legacy-tool backend for Synopsys Synplify synthesis."""

    argtypes = ["vlogdefine", "vlogparam", "generic"]

    @classmethod
    def get_doc(cls, api_ver: int) -> dict[str, Any] | None:
        if api_ver != EDALIZE_DOC_API_VER:
            logger.warning("Invalid API version '%s' for get_doc", api_ver)
            return None
        return {
            "description": "Synopsys Synplify synthesis backend for FuseSoC/Edalize",
            "members": [
                {
                    "name": "executable",
                    "type": "String",
                    "desc": f"Synplify executable name or path (default: {DEFAULT_EXECUTABLE})",
                },
                {
                    "name": "impl_name",
                    "type": "String",
                    "desc": f"Synplify implementation name (default: {DEFAULT_IMPL_NAME})",
                },
                {
                    "name": "impl_type",
                    "type": "String",
                    "desc": f"Synplify implementation type (default: {DEFAULT_IMPL_TYPE})",
                },
                {
                    "name": "result_file",
                    "type": "String",
                    "desc": "Optional output netlist path for 'project -result_file'",
                },
            ],
            "lists": [
                {
                    "name": "cli_options",
                    "type": "String",
                    "desc": "CLI flags passed before the .prj file (default: -batch)",
                },
                {
                    "name": "extra_tcl",
                    "type": "String",
                    "desc": "Extra raw Tcl lines appended to the generated .prj file",
                },
            ],
            "dicts": [
                {
                    "name": "options",
                    "type": "String",
                    "desc": "Mapping of Synplify 'set_option -<key> <value>' settings",
                },
            ],
        }

    def _project_filename(self) -> str:
        return f"{self.name}{PROJECT_FILE_SUFFIX}"

    def _resolve_toplevel(self) -> str:
        if isinstance(self.toplevel, str):
            return self.toplevel.strip()
        if isinstance(self.toplevel, (list, tuple)) and self.toplevel:
            return str(self.toplevel[0]).strip()
        return ""

    def _collect_set_options(self, incdirs: list[str]) -> list[tuple[str, str]]:
        raw_options = self.tool_options.get("options") or {}
        if not isinstance(raw_options, Mapping):
            raise TypeError(
                f"tool_options.options must be a mapping, got {type(raw_options).__name__}"
            )

        normalized_user = {str(k).lstrip("-"): v for k, v in raw_options.items()}
        merged: dict[str, Any] = {}

        toplevel = self._resolve_toplevel()
        if toplevel and OPT_TOP_MODULE not in normalized_user:
            merged[OPT_TOP_MODULE] = toplevel

        if incdirs:
            if OPT_PROJECT_REL_INCLUDES not in normalized_user:
                merged[OPT_PROJECT_REL_INCLUDES] = True
            if OPT_INCLUDE_PATH not in normalized_user:
                merged[OPT_INCLUDE_PATH] = INCLUDE_PATH_SEP.join(incdirs)

        merged.update(normalized_user)
        return [(key, _format_tcl_value(val)) for key, val in merged.items()]

    def configure_main(self) -> None:
        src_files, incdirs = self._get_fileset_files(force_slash=True)
        file_cmds = [
            cmd for src_file in src_files if (cmd := _format_file_cmd(src_file)) is not None
        ]

        hdl_params = [
            (key, self._param_value_str(val, str_quote_style='"'))
            for key, val in (*self.vlogparam.items(), *self.generic.items())
        ]
        hdl_defines = [
            _format_define_expr(key, val, self._param_value_str)
            for key, val in self.vlogdefine.items()
        ]

        template_vars = {
            "name": self.name,
            "file_cmds": file_cmds,
            "impl_name": str(self.tool_options.get("impl_name") or DEFAULT_IMPL_NAME),
            "impl_type": str(self.tool_options.get("impl_type") or DEFAULT_IMPL_TYPE),
            "set_options": self._collect_set_options(incdirs),
            "hdl_params": hdl_params,
            "hdl_defines": hdl_defines,
            "extra_tcl": [str(line) for line in (self.tool_options.get("extra_tcl") or [])],
            "result_file": str(self.tool_options.get("result_file") or ""),
        }
        self.render_template(PROJECT_TEMPLATE, self._project_filename(), template_vars)

    def build_main(self) -> None:
        executable = str(self.tool_options.get("executable") or DEFAULT_EXECUTABLE)
        raw_cli_opts = self.tool_options.get("cli_options")
        cli_opts = (
            list(DEFAULT_CLI_OPTIONS)
            if raw_cli_opts is None
            else [str(opt) for opt in raw_cli_opts]
        )
        self._run_tool(executable, [*cli_opts, self._project_filename()])

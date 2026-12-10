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
# RELEASE VERSION: 1.1
# VERSION DESCRIPTION: Standalone package with dynamic repository path resolution
#-------------------------------------------------------------------------
# RELEASES:
# VERSION    AUTHOR        RELEASE DATE  DESCRIPTION
# 1.0        O. Tsusaki    2026/12/08    First Edition
# 1.1        O. Tsusaki    2026/12/10    Decouple host repo paths into paths.py
#-------------------------------------------------------------------------
# PURPOSE: Hasunosora verification framework package exports
#
#-FHDR--------------------------------------------------------------------

from hs_test.paths import (
    get_build_root,
    get_cores_root,
    get_fusesoc_conf,
    get_repo_root,
    set_repo_root,
)

__all__ = [
    "get_build_root",
    "get_cores_root",
    "get_fusesoc_conf",
    "get_repo_root",
    "set_repo_root",
]

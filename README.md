# hasunosora-hdl-test-tools

This repository is an automated HDL verification framework based on PyTest. It integrate Cocotb and FuseSoC/Edalize to test IP cores by one-command.

## Update in Dec 11, 2026, v0.2.2
Fix ModelSim script error on Windows by add convert backslash paths to POSIX slashes for Tcl/ModelSim.

## Update in Dec 11, 2026, v0.2.1
Add lagecy (non-Cocotb) simulation result support.

Add pass_pattern/fail_pattern for simulators who doesn't return non-0 value when failed.

## Update in Dec 11, 2026, v0.2.0
Add custom simulator runners for VHDL and mixed-language projects, as well as a standalone runner for ModelSim/QuestaSim since the Edalize Flow API does not support it yet.

- `fusesoc.conf` is now required at the repository root.
- Mixed-language targets must set `flow_options.toplevel_lang` (`verilog` or `vhdl`) in the `.core` file.
- ModelSim/QuestaSim runner is not yet verified on a live installation.

## How to integrate to your project

1. Create a `pyproject.toml` under the root of project and add `hasunosora-hdl-test-tools` to it:

```toml
[project]
name = "my-hdl-ip"
version = "0.1.0"
requires-python = ">=3.10"
dependencies = [
    "hasunosora-hdl-test-tools>=0.2.0",
]

[tool.uv.sources]
hasunosora-hdl-test-tools = { git = "https://github.com/hasu-ic-club/hasunosora-hdl-test-tools.git", tag = "v0.2.0" }
# Local development override:
# hasunosora-hdl-test-tools = { path = "../../Specific/hasunosora-hdl-test-tools", editable = true }

[tool.pytest.ini_options]
addopts = "-ra -v"
testpaths = ["test"]
```

2. Add a test entry file (e.g. `test/test_ip.py`):

```python
from hs_test.suites import pytest_generate_tests, test_core_lint, test_sim

__all__ = ["pytest_generate_tests", "test_core_lint", "test_sim"]
```

3. Install dependencies:

```bash
uv sync
```

## Then, you can start the test by these command

```bash
# Run all lint and simulation tests
uv run pytest

# Run lint or simulation only
uv run pytest -m lint
uv run pytest -m sim

# Select simulator, profile, or enable waveforms
uv run pytest -m sim --tool=verilator --profile=quick --waves
uv run pytest -m sim --tool=xcelium --waves
uv run pytest -m sim --tool=vcs --waves
uv run pytest -m sim --tool=modelsim --waves

# Generate Synplify synthesis project via FuseSoC
uv run fusesoc --config=fusesoc.conf run --setup --target=synth <core-vlnv>
```

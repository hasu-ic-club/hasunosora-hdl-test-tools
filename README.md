# hasunosora-hdl-test-tools

This repository is an automated HDL verification framework based on PyTest. It integrate Cocotb and FuseSoC/Edalize to test IP cores by one-command.

## How to integrate to your project

1. Create a `pyproject.toml` under the root of project and add `hasunosora-hdl-test-tools` to it:

```toml
[project]
name = "my-hdl-ip"
version = "0.1.0"
requires-python = ">=3.10"
dependencies = [
    "hasunosora-hdl-test-tools>=0.1.0",
]

[tool.uv.sources]
hasunosora-hdl-test-tools = { git = "https://github.com/hasu-ic-club/hasunosora-hdl-test-tools.git", tag = "v0.1.0" }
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

# Generate Synplify synthesis project via FuseSoC
uv run fusesoc --config=fusesoc.conf run --setup --target=synth <core-vlnv>
```

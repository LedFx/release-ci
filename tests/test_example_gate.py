"""The example's "CI passed" lets nothing through but success."""

import json
import os
import re
import subprocess
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def gate(results: dict[str, str]) -> int:
    workflow = (ROOT / "examples/planned-wheels/ci.yml").read_text()
    job = workflow.split("\n  ci-passed:\n", 1)[1].split("\n  publish-release:\n", 1)[0]
    assert "if: always()" in job
    assert "NEEDS: ${{ toJSON(needs) }}" in job
    assert not re.search(r"(?m)^ +(- )?(continue-on-error|if): (?!always\(\)$)", job)
    script = re.search(r"(?m)^        run: \|\n((?:^          .*\n)+)", job)
    assert script is not None, "The gate decides in a script, not in an expression"
    needs = {name: {"result": result} for name, result in results.items()}
    return subprocess.run(
        ["bash", "-euo", "pipefail", "-c", textwrap.dedent(script.group(1))],
        env={**os.environ, "NEEDS": json.dumps(needs)},
        capture_output=True,
        check=False,
    ).returncode


def test_it_passes_when_every_job_did() -> None:
    assert gate({"lint": "success", "native-wheels": "success"}) == 0


# GitHub says "abandoned" when no runner took a job.
@pytest.mark.parametrize("result", ["failure", "cancelled", "skipped", "abandoned", ""])
def test_it_fails_when_one_job_ended_otherwise(result: str) -> None:
    assert gate({"lint": "success", "native-wheels": result}) != 0

"""version_scope must report artifact-neutral release bumps and only those."""

import os
import re
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from release_ci.version_scope import (
    anchors,
    own_version_hunks_only,
    version_only_change,
)

PKG = "example-pkg"
ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    files = {
        "CHANGELOG.md": "# Changelog\n",
        ".release-please-manifest.json": '{"." : "0.1.0"}',
        "pyproject.toml": '[project]\nname = "example-pkg"\nversion = "0.1.0"\n',
        "uv.lock": '[[package]]\nname = "example-pkg"\nversion = "0.1.0"\n',
        "src/pkg.py": '__version__ = "0.1.0"\n',
    }
    for name, value in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value)
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    _commit(tmp_path, "base")
    return tmp_path


def _commit(repo: Path, message: str) -> None:
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", message],
        cwd=repo,
        check=True,
    )


def rewrite(repo: Path, name: str, text: str) -> None:
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


MANIFESTS = ("pyproject.toml", "uv.lock")


def test_release_prose_and_own_versions_skip(repo: Path) -> None:
    rewrite(repo, "CHANGELOG.md", "# Changelog\n## 0.2.0\n")
    rewrite(
        repo, "pyproject.toml", '[project]\nname = "example-pkg"\nversion = "0.2.0"\n'
    )
    rewrite(repo, "uv.lock", '[[package]]\nname = "example-pkg"\nversion = "0.2.0"\n')
    _commit(repo, "release 0.2.0")
    assert (
        version_only_change(
            repo,
            base="HEAD^",
            head="HEAD",
            package_name=PKG,
            versioned_manifests=MANIFESTS,
        )
        is True
    )


def test_renovate_lock_bump_still_builds(repo: Path) -> None:
    rewrite(
        repo,
        "uv.lock",
        '[[package]]\nname = "example-pkg"\nversion = "0.1.0"\n'
        '[[package]]\nname = "other"\nversion = "9.9.9"\n',
    )
    _commit(repo, "lock maintenance")
    assert (
        version_only_change(
            repo,
            base="HEAD^",
            head="HEAD",
            package_name=PKG,
            versioned_manifests=MANIFESTS,
        )
        is False
    )


def test_dependency_addition_to_pyproject_still_builds(repo: Path) -> None:
    rewrite(
        repo,
        "pyproject.toml",
        '[project]\nname = "example-pkg"\nversion = "0.1.0"\n'
        'dependencies = ["numpy>=2.0"]\n',
    )
    _commit(repo, "add dependency")
    assert (
        version_only_change(
            repo,
            base="HEAD^",
            head="HEAD",
            package_name=PKG,
            versioned_manifests=MANIFESTS,
        )
        is False
    )


def test_source_change_still_builds(repo: Path) -> None:
    rewrite(repo, "src/pkg.py", '__version__ = "0.1.0"\n# changed\n')
    _commit(repo, "code")
    assert (
        version_only_change(
            repo,
            base="HEAD^",
            head="HEAD",
            package_name=PKG,
            versioned_manifests=MANIFESTS,
        )
        is False
    )


def test_prose_only_change_skips(repo: Path) -> None:
    rewrite(repo, "CHANGELOG.md", "# Changelog\nnote\n")
    _commit(repo, "docs")
    assert (
        version_only_change(
            repo,
            base="HEAD^",
            head="HEAD",
            package_name=PKG,
            versioned_manifests=MANIFESTS,
        )
        is True
    )


def test_cargo_hunk_heading_anchor() -> None:
    patch = (
        "diff --git a/Cargo.lock b/Cargo.lock\n"
        '@@ -3 +3 @@ name="example-pkg"\n'
        '-version = "0.1.0"\n'
        '+version = "0.2.0"\n'
    )
    assert own_version_hunks_only(patch, anchors(PKG)) is True
    foreign = patch.replace('name="example-pkg"', 'name="other-pkg"')
    assert own_version_hunks_only(foreign, anchors(PKG)) is False


def test_fails_open_without_git_history(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nversion = "0.1.0"\n')
    assert (
        version_only_change(
            tmp_path,
            base="HEAD^",
            head="HEAD",
            package_name=PKG,
            versioned_manifests=MANIFESTS,
        )
        is False
    )


def test_empty_diff_fails_open(repo: Path) -> None:
    assert (
        version_only_change(
            repo,
            base="HEAD",
            head="HEAD",
            package_name=PKG,
            versioned_manifests=MANIFESTS,
        )
        is False
    )


def action_output(repo: Path, event: str) -> str:
    """Run the composite action's shell step in a repository, as a runner does."""
    action = ROOT / "actions/version-scope"
    script = re.search(
        r"(?m)^      run: \|\n((?:^        .*\n|^\n)+)",
        (action / "action.yml").read_text(),
    )
    assert script is not None
    output = repo / ".git/github-output"
    output.write_text("")
    subprocess.run(
        ["bash", "-eo", "pipefail", "-c", textwrap.dedent(script.group(1))],
        cwd=repo,
        env={
            **os.environ,
            "PATH": os.pathsep.join(
                [str(Path(sys.executable).parent), os.environ["PATH"]]
            ),
            "ACTION_ROOT": str(action / "../.."),
            "PACKAGE_NAME": PKG,
            "VERSIONED_MANIFESTS": "\n".join(MANIFESTS),
            "PROSE_FILES": "",
            "SIMPLE_VERSION_FILES": "",
            "EVENT": event,
            "REF": "refs/heads/gh-readonly-queue/main/pr-2-abc",
            "BEFORE": "",
            "GITHUB_OUTPUT": str(output),
        },
        check=True,
    )
    return output.read_text()


def mark_main(repo: Path) -> None:
    subprocess.run(
        ["git", "update-ref", "refs/remotes/origin/main", "HEAD"], cwd=repo, check=True
    )


def release(repo: Path) -> None:
    rewrite(repo, "CHANGELOG.md", "# Changelog\n## 0.2.0\n")
    rewrite(
        repo, "pyproject.toml", '[project]\nname = "example-pkg"\nversion = "0.2.0"\n'
    )
    _commit(repo, "release 0.2.0")


def code_change(repo: Path) -> None:
    rewrite(repo, "src/pkg.py", '__version__ = "0.1.0"\n# changed\n')
    _commit(repo, "code")


def test_merge_queue_skips_a_release(repo: Path) -> None:
    mark_main(repo)
    release(repo)
    assert action_output(repo, "merge_group") == "version-only=true\n"


def test_merge_queue_builds_a_code_change(repo: Path) -> None:
    mark_main(repo)
    code_change(repo)
    assert action_output(repo, "merge_group") == "version-only=false\n"


def test_merge_queue_counts_the_entries_ahead(repo: Path) -> None:
    mark_main(repo)
    code_change(repo)
    release(repo)
    assert action_output(repo, "merge_group") == "version-only=false\n"


def test_merge_queue_without_origin_main_fails_open(repo: Path) -> None:
    release(repo)
    assert "version-only=true" not in action_output(repo, "merge_group")

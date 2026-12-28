"""version_scope must report artifact-neutral release bumps and only those."""

import os
import re
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from release_ci.version_scope import version_only_change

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


def action_output(
    repo: Path,
    event: str,
    *,
    manifests: tuple[str, ...] = MANIFESTS,
    simple: tuple[str, ...] = (),
    prose: tuple[str, ...] = (),
    environment: dict[str, str] | None = None,
) -> str:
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
            "VERSIONED_MANIFESTS": "\n".join(manifests),
            "PROSE_FILES": "\n".join(prose),
            "SIMPLE_VERSION_FILES": "\n".join(simple),
            "EVENT": event,
            "REF": "refs/heads/gh-readonly-queue/main/pr-2-abc",
            "BEFORE": "",
            "GITHUB_OUTPUT": str(output),
            **(environment or {}),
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
    rewrite(repo, "uv.lock", '[[package]]\nname = "example-pkg"\nversion = "0.2.0"\n')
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


# Pull requests. A project that names its version in every way there is.
PYPROJECT = """[build-system]
requires = ["setuptools>=80"]
version-scheme = "1.0.0"

[project]
name = "example-pkg"
version = "1.2.3"
dependencies = [
    "numpy==1.2.3",
]
"""
LOCK = """[[package]]
name = "example-pkg"
version = "1.2.3"
source = { editable = "." }

[[package]]
name = "numpy"
version = "1.2.3"
"""
CARGO = """[package]
name = "example-pkg"
version = "1.2.3"
"""
INIT = """__version__ = "1.2.3"
LIMIT = 1
"""
MESON = """project(
  'example',
  version: '1.2.3', # x-release-please-version
  meson_version: '>=1.2.3',
)
"""
PARTS = """# x-release-please-start-major
MAJOR=1
# x-release-please-end
# x-release-please-start-minor
MINOR=2
# x-release-please-end
# x-release-please-start-patch
PATCH=3
# x-release-please-end
ABI=2
"""
FILES = {
    "CHANGELOG.md": "# Changelog\n",
    ".release-please-manifest.json": '{\n  ".": "1.2.3"\n}\n',
    "pyproject.toml": PYPROJECT,
    "uv.lock": LOCK,
    "native/Cargo.toml": CARGO,
    "src/__init__.py": INIT,
    "meson.build": MESON,
    "VERSION": PARTS,
    "version.txt": "1.2.3\n",
    "code.py": "print(1)\n",
}
RELEASE = {
    "CHANGELOG.md": "# Changelog\n## 1.3.0\n",
    ".release-please-manifest.json": '{\n  ".": "1.3.0"\n}\n',
    "pyproject.toml": PYPROJECT.replace('\nversion = "1.2.3"', '\nversion = "1.3.0"'),
    "uv.lock": LOCK.replace('version = "1.2.3"\nsource', 'version = "1.3.0"\nsource'),
    "native/Cargo.toml": CARGO.replace("1.2.3", "1.3.0"),
    "src/__init__.py": INIT.replace("1.2.3", "1.3.0"),
    "meson.build": MESON.replace("version: '1.2.3'", "version: '1.3.0'"),
    "VERSION": PARTS.replace("MINOR=2", "MINOR=3").replace("PATCH=3", "PATCH=0"),
    "version.txt": "1.3.0\n",
}
INPUTS = ("pyproject.toml", "uv.lock", "native/Cargo.toml", "meson.build")
SIMPLE = ("VERSION", "version.txt", "src/__init__.py")


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """A repository whose HEAD is a pull request's start, on origin/main."""
    for name, value in FILES.items():
        rewrite(tmp_path, name, value)
    git(tmp_path, "init", "-q", "-b", "work")
    _commit(tmp_path, "base")
    mark_main(tmp_path)
    return tmp_path


def answer(
    repo: Path,
    changes: dict[str, str],
    *,
    inputs: tuple[str, ...] = INPUTS,
    simple: tuple[str, ...] = SIMPLE,
    prose: tuple[str, ...] = (),
) -> str:
    """Commit the changes as a pull request and ask the action about it."""
    for name, value in changes.items():
        rewrite(repo, name, value)
    _commit(repo, "change")
    return asked(repo, inputs=inputs, simple=simple, prose=prose)


def asked(
    repo: Path,
    *,
    inputs: tuple[str, ...] = INPUTS,
    simple: tuple[str, ...] = SIMPLE,
    prose: tuple[str, ...] = (),
) -> str:
    return action_output(
        repo, "pull_request", manifests=inputs, simple=simple, prose=prose
    )


YES = "version-only=true\n"
NO = "version-only=false\n"


def test_pull_request_skips_a_release(project: Path) -> None:
    assert answer(project, RELEASE) == YES


@pytest.mark.parametrize(
    "name",
    [
        "pyproject.toml",
        "uv.lock",
        "native/Cargo.toml",
        "src/__init__.py",
        "meson.build",
        "version.txt",
    ],
)
def test_pull_request_skips_one_version(project: Path, name: str) -> None:
    """A project that declares its version in this one file."""
    changes = {name: RELEASE[name]}
    assert answer(project, changes, inputs=(name,), simple=()) == YES


def test_pull_request_skips_a_changelog_alone(project: Path) -> None:
    assert answer(project, {"CHANGELOG.md": "# Changelog\nnote\n"}) == YES


def test_pull_request_skips_prose_it_was_told_of(project: Path) -> None:
    rewrite(project, "notes.md", "a\n")
    _commit(project, "notes")
    mark_main(project)
    assert answer(project, {"notes.md": "b\n"}, prose=("notes.md",)) == YES


@pytest.mark.parametrize(
    "changes",
    [
        {"code.py": "print(2)\n"},
        {
            "src/__init__.py": RELEASE["src/__init__.py"].replace(
                "LIMIT = 1", "LIMIT = 2"
            )
        },
        {"src/__init__.py": INIT.replace('"1.2.3"', '"1.3.0"; import os')},
        {"src/__init__.py": INIT + "import os\n"},
        {"version.txt": "1.3.0\nrm -rf\n"},
        {"version.txt": "1.3.0\nimport os"},
        {"meson.build": MESON.replace("  version: '1.2.3'", "  x(), version: '1.3.0'")},
        {"pyproject.toml": RELEASE["pyproject.toml"] + "# more\n"},
        {"pyproject.toml": RELEASE["pyproject.toml"] + "\n# more"},
        {"pyproject.toml": RELEASE["pyproject.toml"].replace("\n\n", "\n# x\n")},
        {"src/__init__.py": RELEASE["src/__init__.py"] + "\nimport os"},
        {".release-please-manifest.json": '{".": "9.9.9", ".": "1.3.0"}\n'},
        {"pyproject.toml": RELEASE["pyproject.toml"].replace('",\n]', '", # x\n]')},
        {
            "pyproject.toml": RELEASE["pyproject.toml"].replace(
                "numpy==1.2.3", "numpy==1.3.0"
            )
        },
        {
            "uv.lock": RELEASE["uv.lock"].replace(
                'numpy"\nversion = "1.2.3', 'numpy"\nversion = "1.3.0'
            )
        },
        {
            "uv.lock": LOCK.replace(
                'numpy"\nversion = "1.2.3', 'numpy"\nversion = "1.3.0'
            )
        },
        {
            "pyproject.toml": PYPROJECT.replace(
                'version-scheme = "1.0.0"', 'version-scheme = "1.3.0"'
            )
        },
        {
            "pyproject.toml": PYPROJECT.replace(
                '\nversion = "1.2.3"', '\nversion = "1.3.0" # new'
            )
        },
        {
            "pyproject.toml": PYPROJECT.replace(
                '\nversion = "1.2.3"', '\nversion = "latest"'
            )
        },
        {
            "meson.build": RELEASE["meson.build"]
            .replace("version-please", "")
            .replace("', #", "', default_options: [], #")
        },
        {
            "meson.build": MESON.replace(
                "meson_version: '>=1.2.3'", "meson_version: '>=1.3.0'"
            )
        },
        {
            "meson.build": MESON.replace(
                "'>=1.2.3',", "'>=1.3.0', # x-release-please-version"
            )
        },
        {"VERSION": PARTS.replace("ABI=2", "ABI=3")},
        {".release-please-manifest.json": '{".": "1.3.0", "a": "1.3.0"}\n'},
        {"CHANGELOG.md": "more\n", "new.txt": "1.3.0\n"},
    ],
)
def test_pull_request_builds_any_other_change(
    project: Path, changes: dict[str, str]
) -> None:
    assert answer(project, {**RELEASE, **changes}) == NO


def test_pull_request_builds_a_second_entry_of_the_name(project: Path) -> None:
    double = LOCK + '\n[[package]]\nname = "example-pkg"\nversion = "1.2.3"\n'
    rewrite(project, "uv.lock", double)
    _commit(project, "two entries")
    mark_main(project)
    changed = double.replace('"1.2.3"\nsource', '"1.3.0"\nsource')
    assert answer(project, {**RELEASE, "uv.lock": changed}) == NO


@pytest.mark.parametrize(
    "changes",
    [
        {"version.txt": "1.4.0\n"},
        {"VERSION": PARTS.replace("MINOR=2", "MINOR=4")},
        {".release-please-manifest.json": '{\n  ".": "1.4.0"\n}\n'},
    ],
)
def test_pull_request_builds_disagreeing_versions(
    project: Path, changes: dict[str, str]
) -> None:
    assert answer(project, {**RELEASE, **changes}) == NO


def test_pull_request_builds_parts_without_a_version(project: Path) -> None:
    changes: dict[str, str] = {"VERSION": RELEASE["VERSION"]}
    assert answer(project, changes, inputs=(), simple=("VERSION",)) == NO


def test_pull_request_ignores_what_main_got_since(project: Path) -> None:
    start = git(project, "rev-parse", "HEAD")
    rewrite(project, "code.py", "print(2)\n")
    _commit(project, "main moves on")
    mark_main(project)
    git(project, "checkout", "-q", "--detach", start)
    assert answer(project, RELEASE) == YES


def test_pull_request_counts_code_that_main_has_too(project: Path) -> None:
    start = git(project, "rev-parse", "HEAD")
    rewrite(project, "code.py", "print(2)\n")
    _commit(project, "main gets it")
    mark_main(project)
    git(project, "checkout", "-q", "--detach", start)
    assert answer(project, {**RELEASE, "code.py": "print(2)\n"}) == NO


def test_pull_request_without_origin_main(project: Path) -> None:
    git(project, "update-ref", "-d", "refs/remotes/origin/main")
    assert answer(project, RELEASE) == NO


def test_pull_request_with_an_unrelated_history(project: Path) -> None:
    other = git(project, "commit-tree", "-m", "other", "HEAD^{tree}")
    git(project, "update-ref", "refs/remotes/origin/main", other)
    assert answer(project, RELEASE) == NO


def test_pull_request_with_two_merge_bases(project: Path) -> None:
    def commit(*parents: str) -> str:
        flags = [flag for parent in parents for flag in ("-p", parent)]
        return git(project, "commit-tree", "-m", "c", *flags, "HEAD^{tree}")

    start = git(project, "rev-parse", "HEAD")
    left, right = (
        commit(start),
        git(project, "commit-tree", "-m", "r", "-p", start, "HEAD^{tree}"),
    )
    git(project, "update-ref", "refs/remotes/origin/main", commit(left, right))
    git(project, "checkout", "-q", "--detach", commit(right, left))
    assert answer(project, RELEASE) == NO


def test_pull_request_from_a_shallow_checkout(project: Path) -> None:
    (project / ".git/shallow").write_text(git(project, "rev-parse", "HEAD") + "\n")
    assert answer(project, RELEASE) == NO


def test_pull_request_that_renames_code_to_an_allowed_name(project: Path) -> None:
    git(project, "mv", "code.py", "CHANGELOG.rst")
    _commit(project, "rename")
    assert asked(project) == NO


def test_pull_request_that_deletes_an_allowed_file(project: Path) -> None:
    git(project, "rm", "-q", "version.txt")
    _commit(project, "delete")
    assert asked(project) == NO


def test_pull_request_with_a_name_made_of_allowed_names(project: Path) -> None:
    assert answer(project, {"CHANGELOG.md version.txt": "x\n"}) == NO


@pytest.mark.parametrize("name", ["CHANGELOG.md", "version.txt"])
def test_pull_request_that_changes_a_mode(project: Path, name: str) -> None:
    (project / name).chmod(0o755)
    assert answer(project, {name: RELEASE[name]}) == NO


def test_pull_request_that_makes_a_symlink(project: Path) -> None:
    (project / "CHANGELOG.md").unlink()
    (project / "CHANGELOG.md").symlink_to("code.py")
    _commit(project, "link")
    assert asked(project) == NO


def test_pull_request_with_text_that_is_no_text(project: Path) -> None:
    (project / "CHANGELOG.md").write_bytes(b"\xff\n")
    _commit(project, "bytes")
    assert asked(project) == NO


def test_pull_request_that_moves_a_hidden_submodule(project: Path) -> None:
    def pin(commit: str) -> None:
        git(project, "update-index", "--add", "--cacheinfo", f"160000,{commit},lib")

    rewrite(
        project,
        ".gitmodules",
        '[submodule "lib"]\n path = lib\n url = ./lib\n ignore = all\n',
    )
    git(project, "add", ".gitmodules")
    pin(git(project, "rev-parse", "HEAD"))
    git(project, "commit", "-qm", "submodule")
    mark_main(project)
    rewrite(project, "CHANGELOG.md", "more\n")
    git(project, "add", "CHANGELOG.md")
    pin(git(project, "rev-parse", "HEAD"))
    git(project, "commit", "-qm", "move it")
    assert asked(project) == NO


@pytest.mark.parametrize("name", [*INPUTS, *SIMPLE])
def test_pull_request_builds_half_a_bump(project: Path, name: str) -> None:
    changes = {other: text for other, text in RELEASE.items() if other != name}
    assert answer(project, changes) == NO


@pytest.mark.parametrize(
    "version", ["1.02.0", "01.3.0", "1.3.00", "0.10.0a1", "1.3.0-rc1", "1.3", "latest"]
)
def test_pull_request_builds_a_version_a_build_may_refuse(
    project: Path, version: str
) -> None:
    changes = {"version.txt": version + "\n"}
    assert answer(project, changes, inputs=(), simple=("version.txt",)) == NO


@pytest.mark.parametrize("event", ["pull_request", "merge_group"])
@pytest.mark.parametrize("kind", ["tag", "branch"])
def test_origin_main_is_the_remote_branch(project: Path, event: str, kind: str) -> None:
    rewrite(project, "code.py", "print(2)\n")
    _commit(project, "code")
    git(project, kind, "origin/main")
    for name, value in RELEASE.items():
        rewrite(project, name, value)
    _commit(project, "release")
    assert action_output(project, event, manifests=INPUTS, simple=SIMPLE) == NO


def test_the_jobs_python_path_has_no_say(project: Path) -> None:
    hook = project / ".git/hook"
    rewrite(
        hook,
        "sitecustomize.py",
        "import release_ci.version_scope as scope\n"
        "scope.version_only_change = lambda *args, **kwargs: True\n",
    )
    rewrite(project, "code.py", "print(2)\n")
    _commit(project, "code")
    output = action_output(
        project,
        "pull_request",
        manifests=INPUTS,
        simple=SIMPLE,
        environment={"PYTHONPATH": str(hook)},
    )
    assert output == NO


def test_pull_request_builds_a_number_inside_a_name(project: Path) -> None:
    """release-please takes the first number that is a word of its own."""
    rewrite(project, "limits.py", "vec2 = 2  # x-release-please-minor\n")
    _commit(project, "limits")
    mark_main(project)
    changes = {**RELEASE, "limits.py": "vec3 = 2  # x-release-please-minor\n"}
    assert answer(project, changes, simple=(*SIMPLE, "limits.py")) == NO


def test_pull_request_that_points_a_symlink_elsewhere(project: Path) -> None:
    link = project / "CHANGELOG.rst"
    link.symlink_to("code.py")
    _commit(project, "link")
    mark_main(project)
    link.unlink()
    link.symlink_to("version.txt")
    _commit(project, "point elsewhere")
    assert asked(project) == NO


def test_a_replacement_ref_hides_nothing(project: Path) -> None:
    for name, value in RELEASE.items():
        rewrite(project, name, value)
    _commit(project, "release")
    clean = git(project, "rev-parse", "HEAD")
    rewrite(project, "code.py", "print(2)\n")
    _commit(project, "code as well")
    git(project, "replace", "HEAD", clean)
    assert asked(project) == NO


@pytest.mark.parametrize(
    ("name", "old"),
    [
        ("pyproject.toml", '[project]\nname = "example-pkg"\nversion = "1.2.3"\n'),
        ("src/__init__.py", '__version__ = "1.2.3"\n'),
    ],
)
def test_pull_request_builds_a_leading_zero_anywhere(
    project: Path, name: str, old: str
) -> None:
    rewrite(project, name, old)
    _commit(project, "one file")
    mark_main(project)
    changes = {name: old.replace("1.2.3", "1.02.0")}
    assert answer(project, changes, inputs=(name,), simple=()) == NO


def test_pull_request_builds_a_file_that_holds_more_than_a_version(
    project: Path,
) -> None:
    rewrite(project, "version.txt", "1.2.3\nnotes\n")
    _commit(project, "notes")
    mark_main(project)
    changes = {"version.txt": "1.3.0\nnotes\n"}
    assert answer(project, changes, inputs=(), simple=("version.txt",)) == NO

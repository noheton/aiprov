"""Version metadata: the module constant must match pyproject.toml (issue 74)."""
import pathlib
import re

import aiprov


def test_version_matches_pyproject():
    """Parsed without tomllib on purpose: the support floor is Python 3.10 (tomllib is 3.11+)."""
    pyproject = pathlib.Path(__file__).resolve().parent.parent / "pyproject.toml"
    match = re.search(r'^version = "(.+)"$', pyproject.read_text(encoding="utf-8"), re.M)
    assert match, "pyproject.toml has no version line"
    assert aiprov.__version__ == match.group(1)


def test_version_is_a_release_stamp():
    """No pre-release suffix: the constant must not drift back to an rc stamp (0.2.0rc1 shipped once)."""
    assert "rc" not in aiprov.__version__
    assert aiprov.__version__ == "0.3.0"

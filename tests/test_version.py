"""Version metadata: the module constant must match pyproject.toml (issue 74)."""
import pathlib
import tomllib

import aiprov


def test_version_matches_pyproject():
    pyproject = pathlib.Path(__file__).resolve().parent.parent / "pyproject.toml"
    with open(pyproject, "rb") as fh:
        expected = tomllib.load(fh)["project"]["version"]
    assert aiprov.__version__ == expected


def test_version_is_a_release_stamp():
    """No pre-release suffix: the constant must not drift back to an rc stamp (0.2.0rc1 shipped once)."""
    assert "rc" not in aiprov.__version__
    assert aiprov.__version__ == "0.3.0"

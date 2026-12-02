import pytest
from pydantic import ValidationError

from jangobrain.config import load_settings


def test_defaults(tmp_path):
    s = load_settings(root=tmp_path, env={})
    assert (s.api.host, s.api.port) == ("127.0.0.1", 8710)
    assert s.db_path == tmp_path / "brain" / "data" / "sqlite" / "brain.db"
    assert s.logs_dir == tmp_path / "logs"


def test_default_root_from_env(tmp_path):
    s = load_settings(env={"JANGO_ROOT": str(tmp_path / "x")})
    assert s.root == tmp_path / "x"


def test_yaml_then_env_override(tmp_path):
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "brain.yaml").write_text("api:\n  port: 8800\nlogging:\n  level: debug\n")
    s = load_settings(root=tmp_path, env={})
    assert s.api.port == 8800 and s.logging.level == "DEBUG"
    s = load_settings(root=tmp_path, env={"JANGO_API_PORT": "8900"})
    assert s.api.port == 8900


@pytest.mark.parametrize("host", ["0.0.0.0", "100.64.0.99", "example.com"])
def test_non_loopback_rejected(tmp_path, host):
    with pytest.raises(ValidationError):
        load_settings(root=tmp_path, env={"JANGO_API_HOST": host})


def test_unknown_key_rejected(tmp_path):
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "brain.yaml").write_text("api:\n  prot: 1\n")
    with pytest.raises(ValidationError):
        load_settings(root=tmp_path, env={})


def test_root_in_file_ignored(tmp_path):
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "brain.yaml").write_text("root: /elsewhere\n")
    assert load_settings(root=tmp_path, env={}).root == tmp_path


def test_ensure_runtime_dirs_leaves_vault_alone(tmp_path):
    s = load_settings(root=tmp_path / "r", env={})
    s.ensure_runtime_dirs()
    assert s.sqlite_dir.is_dir() and not (s.brain_dir / "vault").exists()

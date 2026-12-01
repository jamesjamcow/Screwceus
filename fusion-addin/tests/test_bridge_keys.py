import os
import stat

from ScrewceusBridge.bridge.keys import is_valid_key, load_or_create_key, read_key


def _mode(path):
    return stat.S_IMODE(os.stat(path).st_mode)


def test_creates_dir_and_key_with_private_modes(tmp_path):
    key_path = tmp_path / "Application Support" / "Screwceus" / "bridge.key"
    key = load_or_create_key(key_path)
    assert is_valid_key(key) and len(key) == 32
    assert key_path.read_text() == key
    assert _mode(key_path) == 0o600
    assert _mode(key_path.parent) == 0o700


def test_existing_key_is_reused(tmp_path):
    key_path = tmp_path / "bridge.key"
    first = load_or_create_key(key_path)
    assert load_or_create_key(key_path) == first


def test_existing_key_with_whitespace_and_loose_mode(tmp_path):
    key_path = tmp_path / "bridge.key"
    key_path.write_text("0123456789abcdef0123456789abcdef\n")
    os.chmod(key_path, 0o644)
    assert load_or_create_key(key_path) == "0123456789abcdef0123456789abcdef"
    assert _mode(key_path) == 0o600


def test_malformed_key_is_replaced(tmp_path):
    key_path = tmp_path / "bridge.key"
    key_path.write_text("not a key")
    key = load_or_create_key(key_path)
    assert is_valid_key(key)
    assert key_path.read_text() == key
    assert _mode(key_path) == 0o600
    assert not [p for p in tmp_path.iterdir() if p.name.endswith(".tmp")]


def test_read_key_missing_or_bad(tmp_path):
    assert read_key(tmp_path / "daemon.key") is None
    (tmp_path / "daemon.key").write_text("xyz")
    assert read_key(tmp_path / "daemon.key") is None

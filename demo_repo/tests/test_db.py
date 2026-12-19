import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from db import find_user


def test_find_user_returns_known_user():
    assert find_user("alice") == [(1, "alice")]

"""The guard in conftest.py: no test may write to the real withheld pack or the real wallets."""

import os
import shutil
import sqlite3

import pytest

from .conftest import LIVE_PATHS, blocked_writes


@pytest.mark.parametrize("real", LIVE_PATHS, ids=["pack", "wallets", "repo-wallets"])
def test_writes_to_the_real_files_are_refused(real, tmp_path):
    source = tmp_path / "x"
    source.write_text("x")
    target = real / "written-by-a-test"
    tries = [lambda: target.write_text("x"), lambda: target.open("ab"), target.mkdir,
             lambda: os.replace(source, target), lambda: shutil.copy(source, target),
             lambda: os.remove(target), lambda: shutil.rmtree(real), lambda: os.rmdir(real),
             lambda: os.truncate(target, 0), lambda: sqlite3.connect(str(target))]
    for attempt in tries:
        with pytest.raises(PermissionError, match="a test may not write"):
            attempt()
    assert len(blocked_writes) >= len(tries)
    blocked_writes.clear()  # expected here; anywhere else a leftover fails the test
    assert source.read_text() == "x" and not target.exists()


def test_other_writes_still_work(tmp_path):
    (tmp_path / "_withheld").mkdir()
    (tmp_path / "_withheld/__init__.py").write_text("x")
    assert not blocked_writes

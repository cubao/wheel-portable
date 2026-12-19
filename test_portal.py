"""Static regression checks. Integration cases consume local build outputs."""

import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import portal


class Tests(unittest.TestCase):
    def test_wrong_python_abi(self):
        with tempfile.TemporaryDirectory() as d, patch.object(portal, "CACHE", Path(d)):
            root = Path(d) / "cpython-3.12-linux-x86_64-gnu"
            inc = root / "include/python3.12"
            inc.mkdir(parents=True)
            for name in ("Python.h", "pyconfig.h"):
                (inc / name).touch()
            lib = root / "lib/python3.12"
            lib.mkdir(parents=True)
            (lib / "_sysconfigdata_test.py").write_text(
                "build_time_vars={'EXT_SUFFIX':'.cpython-312-darwin.so'}"
            )
            with self.assertRaisesRegex(ValueError, "ABI"):
                portal.sdk("x86_64", "3.12", 28)

    def test_builds(self):
        wheels = list(Path("wheelhouse").glob("notshapely-*.whl"))
        if not wheels:
            self.skipTest("build a wheel first")
        for wheel in wheels:
            with self.subTest(wheel=wheel):
                portal.audit(wheel)

    def test_linux_rejections(self):
        path = next(
            Path("wheelhouse").glob("notshapely-*manylinux*28_x86_64.whl"), None
        )
        if not path:
            self.skipTest("requires x86_64 manylinux 2.28 build")
        with zipfile.ZipFile(path) as z:
            so = z.read(next(n for n in z.namelist() if n.endswith(".so")))
        with self.assertRaisesRegex(ValueError, "architecture"):
            portal.check(so, "aarch64", 28, "_core")
        with self.assertRaisesRegex(ValueError, "GLIBC"):
            portal.check(so, "x86_64", 1, "_core")
        with self.assertRaisesRegex(ValueError, "missing init"):
            portal.check(so, "x86_64", 28, "other")
        with self.assertRaisesRegex(ValueError, "libX"):
            portal.check(so.replace(b"libc.so.6", b"libX.so.6"), "x86_64", 28, "_core")

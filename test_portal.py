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


class BuildInputs(unittest.TestCase):
    def setUp(self):
        import argparse

        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.src = self.root / "notshapely-0.2.0"
        self.src.mkdir()
        (self.src / "pyproject.toml").write_text(
            '[project]\nname="notshapely"\nversion="0.2.0"'
        )
        self.wheel = self.root / "notshapely-0.2.0-cp312-cp312-macosx_11_0_arm64.whl"
        self.wheel.touch()
        self.t = "manylinux_2_28_x86_64"
        self.args = argparse.Namespace(
            project=self.wheel,
            source=None,
            native_wheel=None,
            python="3.12",
            out=self.root,
            target=[self.t],
            force=False,
        )
        self.output = self.root / f"notshapely-0.2.0-cp312-cp312-{self.t}.whl"

    def test_skip_before_host_build(self):
        self.args.project = self.src
        self.output.touch()
        with patch.object(portal, "run") as run:
            self.assertEqual(portal.build_inputs(self.args, self.root)[2], [])
            run.assert_not_called()

    def test_partial_and_force(self):
        self.output.touch()
        self.args.source = self.src
        self.args.target.extend([self.t, "manylinux_2_28_aarch64"])
        self.assertEqual(
            portal.build_inputs(self.args, self.root)[2], ["manylinux_2_28_aarch64"]
        )
        self.args.force = True
        self.assertEqual(
            portal.build_inputs(self.args, self.root)[2],
            [self.t, "manylinux_2_28_aarch64"],
        )

    def test_companion(self):
        import shutil

        with self.assertRaisesRegex(ValueError, "C\\+\\+ sources"):
            portal.build_inputs(self.args, self.root)
        shutil.make_archive(str(self.src), "gztar", self.root, self.src.name)
        src, native, targets = portal.build_inputs(self.args, self.root)
        self.assertTrue((src / "pyproject.toml").exists())
        self.assertEqual((native, targets), (self.wheel, [self.t]))

    def test_unsafe_zip(self):
        path = self.root / "bad.zip"
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("../outside", "x")
        with self.assertRaises(ValueError):
            portal.unpack_source(path, self.root / "extract")
        self.assertFalse((self.root / "outside").exists())

"""Cross-build nanobind extensions with cargo-portable and uv Python SDKs."""

import argparse
import ast
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import tomllib
import zipfile
from io import BytesIO
from pathlib import Path

from elftools.elf.elffile import ELFFile
from packaging.utils import parse_wheel_filename
from packaging.version import Version
from wheel.wheelfile import WheelFile

CACHE = Path(os.getenv("PORTAL_CACHE", Path.home() / ".cache/wheel-portal"))
TARGETS = {
    f"manylinux_2_{v}_{a}": (a, v) for a in ("x86_64", "aarch64") for v in (17, 28)
}


TARGETS.update(macosx_11_0_x86_64=("x86_64", None), macosx_11_0_arm64=("aarch64", None))


TARGETS["musllinux_1_2_x86_64"] = ("x86_64", "musl")


def platform_suffix(arch, v):
    if v == "musl":
        return f"{arch}-linux-musl"
    return f"{arch}-linux-gnu" if v else "darwin"


def run(*args, **kw):
    subprocess.run(args, check=True, **kw)


def sdk(arch, version, v):
    name = f"cpython-{version}-linux-{arch}-gnu"
    if not v:
        name = f"cpython-{version}-macos-{arch}-none"
    if v == "musl":
        name = f"cpython-{version}-linux-{arch}-musl"
    root = CACHE / name
    if not root.exists():
        run("uv", "python", "install", name, "--install-dir", CACHE, "--no-bin")
    inc = root / "include" / f"python{version}"
    for f in ("Python.h", "pyconfig.h"):
        if not (inc / f).is_file():
            raise ValueError(inc / f)
    (data,) = (root / "lib" / f"python{version}").glob("_sysconfigdata*.py")
    cfg = ast.literal_eval(ast.parse(data.read_text()).body[0].value)
    suffix = f".cpython-{version.replace('.', '')}-{platform_suffix(arch, v)}.so"
    if cfg["EXT_SUFFIX"] != suffix or cfg["SOABI"] != suffix[1:-3]:
        raise ValueError("SDK ABI mismatch")
    return inc, suffix


def check(blob, arch, v, module):
    if v is None:
        import struct

        magic, cpu, _, kind, count = struct.unpack_from("<5I", blob)
        if (
            magic != 0xFEEDFACF
            or cpu != {"x86_64": 0x1000007, "aarch64": 0x100000C}[arch]
            or kind != 8
        ):
            raise ValueError("Mach-O architecture or type")
        pos = 32
        versions = []
        for _ in range(count):
            cmd, size = struct.unpack_from("<II", blob, pos)
            if cmd == 0x32:
                versions.append(struct.unpack_from("<I", blob, pos + 12)[0])
            pos += size
        if versions != [11 << 16] or b"_PyInit_" + module.encode() + b"\0" not in blob:
            raise ValueError("deployment or init")
        return
    elf = ELFFile(BytesIO(blob))
    if (
        elf["e_machine"] != {"x86_64": "EM_X86_64", "aarch64": "EM_AARCH64"}[arch]
        or elf["e_type"] != "ET_DYN"
    ):
        raise ValueError("architecture")
    syms = elf.get_section_by_name(".dynsym")
    if any(
        s.name == "rust_eh_personality" and s["st_shndx"] == "SHN_UNDEF"
        for s in syms.iter_symbols()
    ):
        raise ValueError("unresolved Rust personality")
    if not any(
        s.name == "PyInit_" + module and s["st_shndx"] != "SHN_UNDEF"
        for s in syms.iter_symbols()
    ):
        raise ValueError("missing init")
    for t in elf.get_section_by_name(".dynamic").iter_tags():
        if t.entry.d_tag in ("DT_RPATH", "DT_RUNPATH"):
            raise ValueError("runtime path")
        if v == "musl" and t.entry.d_tag == "DT_NEEDED":
            if t.needed != "libc.musl-x86_64.so.1":
                raise ValueError(t.needed)
            continue
        if t.entry.d_tag == "DT_NEEDED" and t.needed not in (
            "libc.so.6",
            "libm.so.6",
            "libpthread.so.0",
            "libdl.so.2",
            "libgcc_s.so.1",
            "librt.so.1",
            "ld-linux-x86-64.so.2",
            "ld-linux-aarch64.so.1",
        ):
            raise ValueError(t.needed)
    need = elf.get_section_by_name(".gnu.version_r")
    if need and v == "musl":
        raise ValueError("unexpected symbol versions")
    if need:
        for _, aux in need.iter_versions():
            for item in aux:
                if item.name.startswith("GLIBC_") and tuple(
                    map(int, item.name[6:].split("."))
                ) > (2, v):
                    raise ValueError(item.name)


def compile_module(src, tmp, target, version, probe):
    arch, v = TARGETS[target]
    inc, suffix = sdk(arch, version, v)
    tmp.mkdir(exist_ok=True)
    cc = Path("/usr/bin/clang++")
    if v:
        triple = f"{arch}-unknown-linux-" + ("musl" if v == "musl" else f"gnu.2.{v}")
        cc = tmp / "cxx"
        cc.write_text(f'#!/bin/sh\nexec cargo portable c++ --target {triple} "$@"\n')
        cc.chmod(0o755)
    module = "_probe" if probe else "_core"
    if probe:
        (tmp / "probe.cpp").write_text("""#include <nanobind/nanobind.h>
#include <nanobind/stl/string.h>
#include <thread>
#include <stdexcept>
NB_MODULE(_probe,m) {
 m.def("test", [](bool fail){
 std::string s;
 std::thread t([&]{s="ok";}); t.join();
 if(fail) throw std::runtime_error(s);
 return s;});
}""")
        body = "nanobind_add_module(_probe probe.cpp)"
    else:
        shutil.copytree(src / "src", tmp / "src")
        cm = (src / "CMakeLists.txt").read_text()
        body = cm[
            cm.index("nanobind_add_module(_core") : cm.index("install(TARGETS _core")
        ]
    # cargo-portable 0.7.3 ARM64 compiler_builtins may reference a Rust
    # personality. Pure C++ targets have no Rust cleanups (_URC_CONTINUE_UNWIND).
    if arch == "aarch64" and v:
        (tmp / "personality.cpp").write_text(
            'extern "C" __attribute__((weak,visibility("hidden"))) int rust_eh_personality(...) { return 8; }'
        )
        body += f"\ntarget_sources({module} PRIVATE personality.cpp)\n"
    (tmp / "CMakeLists.txt").write_text(f'''cmake_minimum_required(VERSION 3.18)
project(portal LANGUAGES CXX)
set(CMAKE_CXX_STANDARD 17)
find_package(Python REQUIRED COMPONENTS Interpreter)
set(Python_VERSION {version})
set(Python_VERSION_MINOR {version.split(".")[1]})
set(Python_INCLUDE_DIRS "{inc}")
set(Python_SOABI "{suffix[1:-3]}")
set(Python_SOSABI abi3)
add_library(Python::Module INTERFACE IMPORTED)
set_property(TARGET Python::Module PROPERTY INTERFACE_INCLUDE_DIRECTORIES "{inc}")
find_package(nanobind CONFIG REQUIRED)
{body}
''')
    import nanobind

    b = tmp / "b"
    run(
        "cmake",
        "-G",
        "Ninja",
        "-S",
        tmp,
        "-B",
        b,
        *(
            ["-DCMAKE_SYSTEM_NAME=Linux"]
            if v
            else [
                "-DCMAKE_SYSTEM_NAME=Darwin",
                "-DCMAKE_OSX_DEPLOYMENT_TARGET=11.0",
                "-DCMAKE_OSX_ARCHITECTURES=" + ("arm64" if arch == "aarch64" else arch),
            ]
        ),
        f"-DCMAKE_SYSTEM_PROCESSOR={arch}",
        f"-DCMAKE_CXX_COMPILER={cc}",
        f"-DPython_EXECUTABLE={sys.executable}",
        f"-Dnanobind_DIR={nanobind.cmake_dir()}",
        "-DCMAKE_BUILD_TYPE=Release",
        "-DCMAKE_AR=" + shutil.which("llvm-ar"),
        "-DCMAKE_RANLIB=" + shutil.which("llvm-ranlib"),
    )
    run("cmake", "--build", b, "-j4")
    so = b / (module + suffix)
    check(so.read_bytes(), arch, v, module)
    return so


def audit(path):
    _, _, _, tags = parse_wheel_filename(path.name)
    (tag,) = tags
    arch, v = TARGETS[tag.platform]
    with WheelFile(str(path)) as z:
        for n in z.namelist():
            blob = z.read(n)
            if n.endswith("/WHEEL") and re.findall(
                r"^Tag: (.*)$", blob.decode(), re.M
            ) != [str(tag)]:
                raise ValueError("tag")
        (so,) = [n for n in z.namelist() if n.endswith((".so", ".pyd", ".dylib"))]
        if (
            tag.abi != tag.interpreter
            or so
            != f"notshapely/_core.cpython-{tag.abi[2:]}-{platform_suffix(arch, v)}.so"
        ):
            raise ValueError("SOABI")
        for name in (
            "__init__.py",
            "py.typed",
            "_core/__init__.pyi",
            "_core/extras.pyi",
        ):
            z.read("notshapely/" + name)
        check(z.read(so), arch, v, "_core")
    print("static checks passed:", path)


def pack(native, so, out, target, version, src):
    abi = "cp" + version.replace(".", "")
    tag = f"{abi}-{abi}-{target}"
    path = out / (native.name.rsplit("-", 3)[0] + "-" + tag + ".whl")
    with zipfile.ZipFile(native) as z, WheelFile(str(path), "w") as w:
        for file in sorted((src / "src/notshapely").iterdir()):
            if file.suffix in (".py", ".md"):
                w.write(str(file), "notshapely/" + file.name)
        for n in z.namelist():
            if n.startswith("notshapely/") and n.endswith((".py", ".md")):
                continue
            if (
                n.endswith("/RECORD")
                or n.startswith("notshapely/_core.")
                and n.endswith((".so", ".pyd"))
            ):
                continue
            data = z.read(n)
            if n.endswith("/WHEEL"):
                data = re.sub(rb"^Tag: .*$", b"Tag: " + tag.encode(), data, flags=re.M)
            w.writestr(n, data)
        w.write(str(so), "notshapely/" + so.name)
    audit(path)
    return path


def unpack_source(path, dest):
    if path.is_dir():
        return path.resolve()
    dest.mkdir()
    if path.name.endswith((".tar.gz", ".tgz")):
        with tarfile.open(path, "r:gz") as archive:
            for member in archive:
                if not (member.isfile() or member.isdir()):
                    raise ValueError(f"unsupported archive member: {member.name}")
                archive.extract(member, dest, filter="data")
    elif path.suffix == ".zip":
        with zipfile.ZipFile(path) as archive:
            for item in archive.infolist():
                if not (dest / item.filename).resolve().is_relative_to(dest.resolve()):
                    raise ValueError(f"unsafe archive path: {item.filename}")
                archive.extract(item, dest)
    else:
        raise ValueError(f"expected source directory, .tar.gz, .tgz or .zip: {path}")
    if (dest / "pyproject.toml").is_file():
        return dest
    roots = list(dest.glob("*/pyproject.toml"))
    if len(roots) != 1:
        raise ValueError("expected one project root containing pyproject.toml")
    return roots[0].parent


def source_version(src):
    project = tomllib.loads((src / "pyproject.toml").read_text()).get("project", {})
    if project.get("name") != "notshapely" or not project.get("version"):
        raise ValueError("expected notshapely with a static project version")
    return Version(project["version"])


def build_inputs(a, tmp):
    source = a.project
    native = a.native_wheel
    if source.suffix == ".whl":
        if native:
            raise ValueError("pass only one wheel")
        native = source
        source = a.source
    elif a.source:
        raise ValueError("--source is only for a .whl input")
    if native:
        if not native.is_file():
            raise FileNotFoundError(native)
        name, version, _, _ = parse_wheel_filename(native.name)
        if name != "notshapely":
            raise ValueError("only notshapely is supported")
        prefix = native.name.rsplit("-", 3)[0]
    if source:
        src = unpack_source(source, tmp / "source")
        src_version = source_version(src)
        if native and version != src_version:
            raise ValueError("native wheel mismatch")
        if not native:
            prefix = f"notshapely-{src_version}"
    else:
        src = None
    abi = "cp" + a.python.replace(".", "")
    targets = []
    for t in dict.fromkeys(a.target):
        output = a.out / f"{prefix}-{abi}-{abi}-{t}.whl"
        if output.is_file() and not a.force:
            print("skip existing:", output)
        else:
            targets.append(t)
    if not targets:
        return None, None, []
    if not src:
        for ext in (".tar.gz", ".tgz", ".zip"):
            candidate = native.with_name(f"{name}-{version}{ext}")
            if candidate.is_file():
                break
        else:
            raise ValueError(
                "binary wheel needs C++ sources: supply --source DIR or matching .tar.gz alongside wheel"
            )
        src = unpack_source(candidate, tmp / "source")
        if source_version(src) != version:
            raise ValueError("native wheel mismatch")
    if not native:
        host = tmp / "host"
        shutil.copytree(
            src,
            host,
            ignore=shutil.ignore_patterns(
                ".git", ".venv", "build", "dist", "__pycache__", "*.whl"
            ),
        )
        run(sys.executable, "-m", "build", "-wnx", host)
        (native,) = (host / "dist").glob("*.whl")
        if native.name.rsplit("-", 3)[0] != prefix:
            raise ValueError("built wheel mismatch")
    return src, native, targets


def publish(path, out):
    # Never leave a partial wheel that a later invocation might skip.
    with tempfile.TemporaryDirectory(dir=out) as stage:
        staged = Path(stage) / path.name
        shutil.copy2(path, staged)
        staged.replace(out / path.name)
    print("built:", out / path.name)


def main():
    p = argparse.ArgumentParser(prog="wheel-portable")
    sub = p.add_subparsers(required=True, dest="cmd")
    sub.add_parser("doctor")
    sub.add_parser("audit").add_argument("paths", type=Path, nargs="+")
    for cmd in ("build", "probe", "sdk"):
        q = sub.add_parser(cmd)
        if cmd == "sdk":
            q.add_argument("fetch", choices=["fetch"])
        if cmd == "build":
            q.add_argument(
                "project",
                type=Path,
                help="source directory, sdist (.tar.gz/.zip) or .whl",
            )
            q.add_argument("--source", type=Path, help="sources for a wheel input")
            q.add_argument(
                "--force", action="store_true", help="rebuild existing outputs"
            )
            q.add_argument("--native-wheel", type=Path)
        q.add_argument("--python", default="3.12", choices=["3.12", "3.13", "3.14"])
        q.add_argument("--target", action="append", required=True, choices=TARGETS)
        q.add_argument(
            "--out", "-o", "--output-dir", type=Path, default=Path("wheelhouse")
        )
    a = p.parse_args()
    if a.cmd == "doctor":
        for exe in ("uv", "cmake", "ninja", "llvm-ar", "llvm-ranlib", "cargo-portable"):
            print(exe, shutil.which(exe) or "MISSING")
        run("rustup", "target", "list", "--installed")
        return
    if a.cmd == "audit":
        for path in a.paths:
            audit(path)
        return
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        src = None
        if a.cmd == "build":
            try:
                src, native, targets = build_inputs(a, tmp)
            except (ValueError, OSError, tarfile.TarError, zipfile.BadZipFile) as e:
                p.error(str(e))
        else:
            targets = dict.fromkeys(a.target)
        for t in targets:
            if a.cmd == "sdk":
                print(sdk(TARGETS[t][0], a.python, TARGETS[t][1]))
                continue
            so = compile_module(src, tmp / t, t, a.python, a.cmd == "probe")
            a.out.mkdir(parents=True, exist_ok=True)
            if a.cmd == "probe":
                dest = a.out / t
                dest.mkdir(exist_ok=True)
                shutil.copy2(so, dest)
            else:
                publish(pack(native, so, tmp, t, a.python, src), a.out)


if __name__ == "__main__":
    main()

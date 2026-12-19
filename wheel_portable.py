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

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib
import zipfile
from io import BytesIO
from pathlib import Path

from elftools.elf.elffile import ELFFile
from packaging.utils import canonicalize_name, parse_wheel_filename
from packaging.version import Version
from wheel.wheelfile import WheelFile

CACHE = Path(os.getenv("WHEEL_PORTABLE_CACHE", Path.home() / ".cache/wheel-portable"))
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
            or kind != (8 if module else 2)
        ):
            raise ValueError("Mach-O architecture or type")
        pos = 32
        versions = []
        for _ in range(count):
            cmd, size = struct.unpack_from("<II", blob, pos)
            if cmd == 0x32:
                versions.append(struct.unpack_from("<I", blob, pos + 12)[0])
            pos += size
        if versions != [11 << 16] or (
            module and b"_PyInit_" + module.encode() + b"\0" not in blob
        ):
            raise ValueError("deployment or init")
        return
    elf = ELFFile(BytesIO(blob))
    if elf["e_machine"] != {"x86_64": "EM_X86_64", "aarch64": "EM_AARCH64"}[
        arch
    ] or elf["e_type"] not in (("ET_DYN",) if module else ("ET_DYN", "ET_EXEC")):
        raise ValueError("architecture")
    syms = elf.get_section_by_name(".dynsym")
    if any(
        s.name == "rust_eh_personality" and s["st_shndx"] == "SHN_UNDEF"
        for s in syms.iter_symbols()
    ):
        raise ValueError("unresolved Rust personality")
    if module and not any(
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


def cmake_python(workspace, version, project):
    # FindPython checks the interpreter and target headers for matching minors.
    if version == f"{sys.version_info.major}.{sys.version_info.minor}":
        import nanobind
        import pybind11

        return sys.executable, nanobind.cmake_dir(), pybind11.get_cmake_dir()
    env = workspace / "cmake-python"
    python = env / "bin/python"
    if not python.exists():
        run("uv", "venv", "--python", version, env)
        config = project / "pyproject.toml"
        requirements = (
            tomllib.loads(config.read_text())
            .get("build-system", {})
            .get("requires", [])
            if config.exists()
            else []
        )
        run(
            "uv",
            "pip",
            "install",
            "--python",
            python,
            "nanobind>=2.10",
            "pybind11>=2.12",
            *requirements,
            cwd=project,
        )
    dirs = subprocess.check_output(
        [
            python,
            "-c",
            "import nanobind,pybind11;print(nanobind.cmake_dir());print(pybind11.get_cmake_dir())",
        ],
        text=True,
    ).splitlines()
    return python, *dirs


def compile_project(src, tmp, target, version, probe):
    arch, v = TARGETS[target]
    inc, suffix = sdk(arch, version, v)
    tmp.mkdir(exist_ok=True)
    cxx, cc = Path("/usr/bin/clang++"), Path("/usr/bin/clang")
    if v:
        triple = f"{arch}-unknown-linux-" + ("musl" if v == "musl" else f"gnu.2.{v}")
        cxx, cc = tmp / "cxx", tmp / "cc"
        for wrapper, driver in ((cc, "cc"), (cxx, "c++")):
            wrapper.write_text(
                f'#!/bin/sh\nexec cargo portable {driver} --target {triple} "$@"\n'
            )
            wrapper.chmod(0o755)
    project = tmp / "project"
    if probe:
        project.mkdir()
        (project / "probe.cpp").write_text("""#include <nanobind/nanobind.h>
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
        (project / "CMakeLists.txt").write_text("""cmake_minimum_required(VERSION 3.18)
project(probe LANGUAGES CXX)
find_package(Python REQUIRED COMPONENTS Interpreter Development.Module)
find_package(nanobind CONFIG REQUIRED)
nanobind_add_module(_probe probe.cpp)
""")
        name, release = "probe", "0.1"
    else:
        copy_project(src, project)
        meta = tomllib.loads((src / "pyproject.toml").read_text())["project"]
        name, release = meta["name"].replace("-", "_"), meta["version"]
    # Keep the project's CMake graph. Record actual output paths after all
    # subdirectories have configured, without running install-time stubgen.
    if arch == "aarch64" and v:
        (tmp / "personality.cpp").write_text(
            'extern "C" __attribute__((weak,visibility("hidden"))) int rust_eh_personality(...) { return 8; }'
        )
    with (project / "CMakeLists.txt").open("a") as cm:
        cm.write(r"""
function(wheel_portable_collect dir)
  get_property(targets DIRECTORY "${dir}" PROPERTY BUILDSYSTEM_TARGETS)
  foreach(t IN LISTS targets)
    get_target_property(kind "${t}" TYPE)
    if(kind STREQUAL "MODULE_LIBRARY" OR kind STREQUAL "EXECUTABLE")
      if(kind STREQUAL "MODULE_LIBRARY")
        set_property(TARGET "${t}" PROPERTY SUFFIX "${WHEEL_PORTABLE_SUFFIX}")
      endif()
      if(EXISTS "${WHEEL_PORTABLE_ROOT}/personality.cpp")
        target_sources("${t}" PRIVATE "${WHEEL_PORTABLE_ROOT}/personality.cpp")
      endif()
      file(GENERATE OUTPUT "${WHEEL_PORTABLE_ROOT}/${t}.artifact" CONTENT "$<TARGET_FILE:${t}>")
    endif()
  endforeach()
  get_property(children DIRECTORY "${dir}" PROPERTY SUBDIRECTORIES)
  foreach(child IN LISTS children)
    wheel_portable_collect("${child}")
  endforeach()
endfunction()
wheel_portable_collect("${CMAKE_SOURCE_DIR}")
""")
    interpreter, nb_dir, pb_dir = cmake_python(tmp.parent, version, project)

    b = tmp / "b"
    run(
        "cmake",
        "-G",
        "Ninja",
        "-S",
        project,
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
        f"-DCMAKE_CXX_COMPILER={cxx}",
        f"-DCMAKE_C_COMPILER={cc}",
        f"-DPython_EXECUTABLE={interpreter}",
        f"-DPython_INCLUDE_DIR={inc}",
        f"-DPython3_INCLUDE_DIR={inc}",
        f"-DPython3_EXECUTABLE={interpreter}",
        f"-DWHEEL_PORTABLE_SUFFIX={suffix}",
        f"-DWHEEL_PORTABLE_ROOT={tmp}",
        f"-DSKBUILD_SOABI={suffix[1:-3]}",
        "-DSKBUILD=ON",
        f"-DSKBUILD_PROJECT_NAME={name}",
        f"-DSKBUILD_PROJECT_VERSION={release}",
        f"-Dpybind11_DIR={pb_dir}",
        "-DPYBIND11_FINDPYTHON=ON",
        "-DBUILD_TESTS=OFF",
        "-DBUILD_EXAMPLES=OFF",
        "-DCMAKE_INTERPROCEDURAL_OPTIMIZATION=OFF",
        f"-Dnanobind_DIR={nb_dir}",
        "-DCMAKE_BUILD_TYPE=Release",
        "-DCMAKE_AR=" + shutil.which("llvm-ar"),
        "-DCMAKE_RANLIB=" + shutil.which("llvm-ranlib"),
    )
    run("cmake", "--build", b, "-j4")
    outputs = {}
    for manifest in tmp.glob("*.artifact"):
        artifact = Path(manifest.read_text())
        if not artifact.is_file():
            continue
        if artifact.name in outputs:
            raise ValueError(f"ambiguous binary: {artifact.name}")
        outputs[artifact.name] = artifact
    if probe:
        so = outputs["_probe" + suffix]
        check(so.read_bytes(), arch, v, "_probe")
    return outputs


def copy_project(src, dest):
    shutil.copytree(
        src,
        dest,
        ignore=shutil.ignore_patterns(
            ".git", ".venv*", "build", "dist", "__pycache__", "*.whl"
        ),
    )


def binary(data):
    return data[:4] in (
        b"\x7fELF",
        b"\xcf\xfa\xed\xfe",
        b"\xca\xfe\xba\xbe",
        b"\xca\xfe\xba\xbf",
    ) or data.startswith(b"MZ")


def extension(name):
    return re.fullmatch(
        r"([A-Za-z_]\w*)(?:\.(?:cpython-|cp\d)[^.]+)?\.(?:so|pyd)", Path(name).name
    )


def audit(path):
    _, _, _, tags = parse_wheel_filename(path.name)
    (tag,) = tags
    arch, v = TARGETS[tag.platform]
    suffix = f".cpython-{tag.abi[2:]}-{platform_suffix(arch, v)}.so"
    if tag.abi != tag.interpreter or not re.fullmatch(r"cp\d+", tag.abi):
        raise ValueError("unsupported ABI")
    modules = 0
    with WheelFile(str(path)) as z:
        (metadata,) = [n for n in z.namelist() if n.endswith(".dist-info/WHEEL")]
        for n in z.namelist():
            blob = z.read(n)
            if n == metadata and re.findall(r"^Tag: (.*)$", blob.decode(), re.M) != [
                str(tag)
            ]:
                raise ValueError("tag")
            m = extension(n)
            if m:
                if not n.endswith(suffix):
                    raise ValueError("SOABI")
                check(blob, arch, v, m[1])
                modules += 1
            elif binary(blob):
                check(blob, arch, v, None)
    if not modules:
        raise ValueError("missing CPython extension")
    print("static checks passed:", path)


def pack(native, outputs, out, target, version):
    abi = "cp" + version.replace(".", "")
    tag = f"{abi}-{abi}-{target}"
    suffix = f".cpython-{abi[2:]}-{platform_suffix(*TARGETS[target])}.so"
    path = out / (native.name.rsplit("-", 3)[0] + "-" + tag + ".whl")
    with zipfile.ZipFile(native) as z, WheelFile(str(path), "w") as w:
        for n in z.namelist():
            if n.endswith(("/RECORD", "/RECORD.jws", "/RECORD.p7s")):
                continue
            data = z.read(n)
            m = extension(n)
            if m or binary(data):
                filename = m[1] + suffix if m else Path(n).name
                if filename not in outputs:
                    raise ValueError(f"no target replacement for {n}")
                w.write(str(outputs[filename]), str(Path(n).with_name(filename)))
                continue
            if n.endswith(".dist-info/WHEEL"):
                data = re.sub(rb"^Tag: .*$", b"Tag: " + tag.encode(), data, flags=re.M)
            w.writestr(z.getinfo(n), data)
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
                if hasattr(tarfile, "data_filter"):
                    archive.extract(member, dest, filter="data")
                else:
                    # Older Python 3.10/3.11 patch releases lack extraction filters.
                    output = (dest / member.name).resolve()
                    if not output.is_relative_to(dest.resolve()):
                        raise ValueError(f"unsafe archive path: {member.name}")
                    if member.isdir():
                        output.mkdir(parents=True, exist_ok=True)
                    else:
                        output.parent.mkdir(parents=True, exist_ok=True)
                        with (
                            archive.extractfile(member) as data,
                            output.open("wb") as stream,
                        ):
                            shutil.copyfileobj(data, stream)
                        output.chmod(member.mode & 0o755)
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


def identity(src):
    project = tomllib.loads((src / "pyproject.toml").read_text()).get("project", {})
    if not project.get("name") or not project.get("version"):
        raise ValueError("expected a static project name and version")
    return canonicalize_name(project["name"], validate=True), Version(
        project["version"]
    )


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
        prefix = native.name.rsplit("-", 3)[0]
    if source:
        src = unpack_source(source, tmp / "source")
        src_name, src_version = identity(src)
        if native and (name, version) != (src_name, src_version):
            raise ValueError("native wheel mismatch")
        if not native:
            prefix = src_name.replace("-", "_") + f"-{src_version}"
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
            candidate = native.with_name(native.name.split("-")[0] + f"-{version}{ext}")
            if candidate.is_file():
                break
        else:
            raise ValueError(
                "binary wheel needs C++ sources: supply --source DIR or matching .tar.gz alongside wheel"
            )
        src = unpack_source(candidate, tmp / "source")
        if identity(src) != (name, version):
            raise ValueError("native wheel mismatch")
    if not (src / "CMakeLists.txt").is_file():
        raise ValueError("expected CMakeLists.txt in the project root")
    if not native:
        host = tmp / "host"
        copy_project(src, host)
        run(
            sys.executable,
            "-m",
            "build",
            "-wnx",
            "-Ccmake.define.BUILD_TESTS=OFF",
            "-Ccmake.define.BUILD_EXAMPLES=OFF",
            host,
        )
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
        q.add_argument(
            "--python", default="3.12", choices=["3.10", "3.11", "3.12", "3.13", "3.14"]
        )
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
            outputs = compile_project(src, tmp / t, t, a.python, a.cmd == "probe")
            a.out.mkdir(parents=True, exist_ok=True)
            if a.cmd == "probe":
                dest = a.out / t
                dest.mkdir(exist_ok=True)
                shutil.copy2(next(iter(outputs.values())), dest)
            else:
                publish(pack(native, outputs, tmp, t, a.python), a.out)


if __name__ == "__main__":
    main()

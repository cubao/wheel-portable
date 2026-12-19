# wheel-portal

Cross-build Linux and macOS wheels for CPython extensions written with
nanobind, pybind11, or both. The package is called `wheel-portal` and the
command is `wheel-portable`.

The build runs on the host without executing target Python. On Apple Silicon,
[cargo-portable](https://github.com/messense/cargo-portable)
supplies the Linux compiler, linker, and C++ runtime. Apple
Clang builds the macOS targets. Docker is optional and used for Linux tests.

Examples below use [notshapely](https://github.com/cubao/notshapely) for nanobind
and [geobuf-cpp](https://github.com/cubao/geobuf-cpp) for pybind11.

## Quick start

Use Python 3.10 or later. Install uv, rustup, cargo-portable (tested with
0.7.3), and LLVM with `clang`, `llvm-ar`, and `llvm-ranlib` on your PATH.
Install the Apple Command Line Tools for macOS targets.

```sh
uv tool install wheel-portal
rustup target add x86_64-unknown-linux-gnu
wheel-portable doctor
wheel-portable probe --target manylinux_2_28_x86_64
wheel-portable build ./my-project --target manylinux_2_28_x86_64 -o artifacts
wheel-portable audit artifacts/*.whl
```

You can also install the CLI from the repository root with
`uv tool install --python 3.12 .`. A complete source distribution (sdist)
is enough to build a project. You do not need sibling checkouts of the
project or toolchain repositories. The first run may download SDKs and
build dependencies.

### Host and target Python

`--python` selects the target CPython minor version. Choices are 3.10,
3.11, 3.12 (default), 3.13, and 3.14, subject to SDK and dependency
availability. Python 3.10 hosts use tomli to read project metadata.

When the host and target minor versions differ, uv prepares a temporary
host interpreter matching the target minor and installs the bindings and
declared build requirements there. This lets CMake match the interpreter
version to the target headers.

```sh
wheel-portable build examples/mixed --python 3.10 --target manylinux_2_28_x86_64
```

## Supported projects

Use scikit-build-core and CMake with a root `CMakeLists.txt` and a
`pyproject.toml` declaring static `project.name` and `project.version`.
The project and its dependencies must support cross-compilation.

The CLI supports `nanobind_add_module`, `pybind11_add_module`, and
`python_add_library(... MODULE ... WITH_SOABI)`. A wheel can contain
multiple extensions. The distribution name, import path, and CMake target
names can differ.

- The host environment includes nanobind and pybind11. Install any additional
  project build dependencies in the same environment.
- A native wheel supplies the package layout, Python modules, data, type
  stubs, and metadata. The CLI matches extensions and bundled executables
  by filename. Missing replacements and duplicate target filenames fail
  the build.
- The build sets `BUILD_EXAMPLES` and `BUILD_TESTS` to `OFF`. Custom
  scikit-build settings may need corresponding target CMake options.
- Current limits include Windows MSVC, abi3, identically named extensions
  in different directories, automatic bundling of third-party shared
  libraries, and generators that must execute target Python.

## Inputs and outputs

Only build trusted sources. The host build executes project code. The
following examples use a source tree, an sdist, or a wheel from the same
release.

```sh
# Build from a source directory.
wheel-portable build ./notshapely --target manylinux_2_28_x86_64 -o ./artifacts

# Build two targets from one sdist.
wheel-portable build dist/notshapely-0.2.0.tar.gz \
  --target manylinux_2_28_x86_64 --target manylinux_2_28_aarch64 \
  --output-dir ./artifacts

# Use a wheel as the template and find the matching sdist beside it.
wheel-portable build dist/notshapely-0.2.0-cp312-cp312-macosx_27_0_arm64.whl \
  --target musllinux_1_2_x86_64 --out ./artifacts

# Supply sources explicitly and replace an existing output.
wheel-portable build dist/notshapely-0.2.0-cp312-cp312-macosx_27_0_arm64.whl \
  --source ./notshapely --target manylinux_2_28_x86_64 -o ./artifacts --force
```

A binary wheel usually omits C++ sources. For a wheel input, the CLI uses
`--source` first, then looks beside the wheel for a matching name and
version with a `.tar.gz`, `.tgz`, or `.zip` extension, in that order.
Any target that needs compilation requires source code. Archives can
contain project files at the root or in one top-level directory. Tar
archives may contain only directories and regular files.

### Repeated builds

`-o`, `--out`, and `--output-dir` select the output directory. The default
is `wheelhouse/` under the current working directory. The CLI creates the
directory as needed and replaces each output atomically after static checks.
If a later target fails, earlier outputs remain available.

**Existing wheels are skipped by exact filename.** The CLI processes each
target once. If all outputs exist, it skips the native build, SDK downloads,
and CMake. Source archives still need extraction to read the version.

Each compilation uses a fresh temporary directory. The CLI does not compare
source contents, timestamps, or build flags, or validate skipped files.
Use `--force` or a fresh output directory after changing code or tools without
bumping the version. Run `wheel-portable audit artifacts/*.whl` to check
existing wheels separately.

## Local development

The repository launcher `./wheel-portable` uses the ignored `.venv` and
`.tools` directories and looks for Homebrew LLVM on Apple Silicon. The
project pins CMake 3.31 because CMake 4 selected an incompatible SDK on the
test Mac.

```sh
uv venv --python 3.12
uv pip install -e .
rustup target add x86_64-unknown-linux-gnu aarch64-unknown-linux-gnu x86_64-unknown-linux-musl
./wheel-portable doctor
./wheel-portable sdk fetch --target manylinux_2_28_x86_64
.venv/bin/python -m unittest
```

### Mixed bindings

[The mixed example](examples/mixed) ships as `portal-example` and imports as
`coords`. It implements `_north` with nanobind and `_east` with pybind11.

```sh
./wheel-portable build examples/mixed --target manylinux_2_28_x86_64
./verify.sh wheelhouse/portal_example-*-cp312-cp312-manylinux_2_28_x86_64.whl examples/mixed
```

### geobuf-cpp

The geobuf extra installs cubao-headers. For a standalone installation,
run `uv tool install 'wheel-portal[geobuf]'`.

```sh
uv pip install -e '.[geobuf]'
./wheel-portable build ../geobuf-cpp \
    --target manylinux_2_28_x86_64 --target manylinux_2_28_aarch64
./verify.sh wheelhouse/pybind11_geobuf-*manylinux_2_28_x86_64.whl ../geobuf-cpp
```

### notshapely

```sh
./wheel-portable build ../notshapely --python 3.12 \
  --target manylinux_2_28_x86_64 --target manylinux_2_28_aarch64 \
  --target manylinux_2_17_x86_64 --target manylinux_2_17_aarch64 \
  --target musllinux_1_2_x86_64 \
  --target macosx_11_0_arm64 --target macosx_11_0_x86_64
./wheel-portable audit wheelhouse/notshapely-*.whl
./verify.sh wheelhouse/notshapely-*manylinux_2_28_x86_64.whl ../notshapely
```

For Linux wheels, `verify.sh` selects Python from the wheel's CPython tag.
It mounts the host project read-only and copies tests and fixtures into
a writable container directory. Set `IMAGE` to override the container image.
For offline testing, put dependencies in `wheelhouse/deps` and set
`PIP_NO_INDEX=1`.

## How the build works

1. uv installs [python-build-standalone](https://github.com/astral-sh/python-build-standalone)
   under `PORTAL_CACHE`. The installed
   CLI defaults to `~/.cache/wheel-portal`, and the repository launcher uses
   `.tools/sdk`. The CLI checks target headers and reads `SOABI` and
   `EXT_SUFFIX` from literal values in `_sysconfigdata`. For local
   cargo-portable data, point `CARGO_PORTABLE_DATA` at the directory holding
   the Linux and libc++ archives. Upstream hash checks still apply.
2. scikit-build-core builds the native template in a temporary source copy.
   Pass `--native-wheel` to reuse a complete template built from the same
   sources. The CLI checks only the project name and version for a match.
3. CMake runs the project's own configuration in a temporary copy with the
   target headers, SOABI, and extension suffix. The CLI collects artifacts
   recursively. Linux uses cargo-portable wrappers. macOS uses Apple Clang
   with `-arch`. Pure C++ Linux ARM64 builds supply a weak, hidden unwind
   function for a `rust_eh_personality` reference in cargo-portable 0.7.3
   compiler builtins. This workaround is unsuitable for modules containing Rust.
4. The CLI replaces template binaries, updates `WHEEL` tags, and regenerates
   `RECORD`. It checks architecture, module entry points, suffixes, Linux
   dependencies and glibc symbol versions, or the Mach-O deployment target.
   Run auditwheel and import tests on the target before distribution.

## Validation history

On 2026-12-19 the initial notshapely 0.2.0 build (commit `6f564ea`) used
an ARM64 Mac, CPython 3.12.10, target SDK 3.12.14, and nanobind 3.1.0.
Rust 1.98.1 shipped an LLVM version incompatible with embedded Clang, so
Linux builds used Homebrew Clang 20. The macOS build used Apple Clang 21
because rust-lld could not parse an architecture in the SDK's `libSystem.tbd`.

| CPython 3.12 target | Test environment | pytest per wheel |
|---|---|---|
| manylinux 2.17 and 2.28 x86_64 | manylinux 2.28 container. Both passed auditwheel's 2.17 compatibility check. | 6,051 passed, 25 skipped |
| manylinux 2.17 and 2.28 aarch64 | Python 3.12 slim ARM64 container | 6,051 passed, 25 skipped |
| musllinux 1.2 x86_64 | Python 3.12 Alpine container | 6,051 passed, 25 skipped |
| macOS 11 ARM64 | Host Mac | 6,051 passed, 25 skipped |
| macOS 11 x86_64 | Static Mach-O checks only. The host could not run Intel Python. | Not run |

The Linux x86_64 probe also tested threads, string returns, and C++ exception
translation. The first builds exposed missing Python files in the template
and an unresolved ARM64 symbol. The table reflects the corrected builds.

After generalizing the CMake integration, we repeated these checks:

- geobuf-cpp 0.2.6 (`7949fec`) passed 54 tests each on manylinux 2.28
  x86_64 and ARM64. Both wheels included the extension and `pbf_decoder`.
- notshapely passed 6,051 tests with 25 skipped on manylinux 2.28 x86_64.
- The mixed example loaded both extensions on Linux x86_64 and macOS ARM64.
  Python 3.10 and 3.12 hosts each produced a cp310 wheel whose extensions
  ran under Python 3.10 on Linux x86_64.

The other rows describe the initial implementation. We did not test on
glibc 2.17 or macOS 11 directly. Dependencies may require newer systems.
Performance, abi3, and CPython 3.13 and 3.14 remain unverified. The experiments
left upstream CI unchanged and did not publish the example projects to PyPI.

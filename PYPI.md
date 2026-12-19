# wheel-portable

Cross-build CPython wheels for CMake projects using nanobind, pybind11, or both.
The installed command is `wheel-portable`. Tested on Apple Silicon with Linux
and macOS targets. This is an experimental build tool.

## Installation

Use Python 3.10 or newer. Install uv, Rust via rustup, cargo-portable and
LLVM (including clang, llvm-ar and llvm-ranlib) separately. Make sure the
tools are on PATH. macOS targets require Apple Command Line Tools.

```sh
uv tool install wheel-portable
rustup target add x86_64-unknown-linux-gnu
wheel-portable doctor
wheel-portable probe --python 3.10 --target manylinux_2_28_x86_64
```

## Build wheels

```sh
wheel-portable build ./my-project --python 3.10 --target manylinux_2_28_x86_64 -o wheelhouse
wheel-portable audit wheelhouse/*.whl
```

Use a trusted source directory or source archive (.tar.gz, .tgz, .zip).
An existing wheel can supply the package layout and metadata if you also
supply matching sources with `--source` or place the matching sdist beside it.
Builds execute project code. Existing output names are skipped unless you
pass `--force`. Repeat `--target` for additional platforms.

The target defaults to CPython 3.12. The build uses uv to obtain Python SDKs.
When targeting a different Python minor, uv also prepares a temporary
host interpreter with the project's build requirements for CMake.

Projects need a root CMakeLists.txt, static project name and version in
pyproject.toml, and a working native wheel build. The host environment must
include any extra build dependencies. Use `uv tool install --with PACKAGE wheel-portable`
to add one. The geobuf extra provides cubao-headers.

Supported targets include manylinux 2.17 and 2.28 on x86_64 and aarch64,
musllinux 1.2 on x86_64, and macOS 11 on x86_64 and arm64. Support depends
on target SDK availability. Windows, abi3 and automatic bundling of third-party
shared libraries are outside the current scope. Run the wheel on its target
and verify distribution policy before publishing it.

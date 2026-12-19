# wheel-portal

在 Apple Silicon Mac 上把 nanobind 和 pybind11 扩展编译成 Linux 和 macOS wheel。Linux 由 cargo-portable 提供编译、链接和 C++ runtime。构建阶段只运行宿主 Python，Docker 仅用于验证 Linux 产物。

## 独立使用

wheel-portal 是可单独安装的 Python 包，命令名是 `wheel-portable`。不需要相邻的 cargo-portable、nanobind、manylinux 或 python-build-standalone 源码仓库。提供完整 sdist 时也不用 checkout 项目仓库。

独立安装需要宿主 Python 3.10+。从 PyPI 安装可用 `uv tool install wheel-portal`。在仓库根目录执行以下命令即可将 CLI 装进独立环境，随后可切换到其他目录使用。安装会拉取 Python 依赖。编译时还需要下文列出的外部工具和目标 SDK，首次运行可能联网。

```sh
uv tool install --python 3.12 .
wheel-portable doctor
```

仓库内的 `./wheel-portable` 是开发启动脚本，使用本地 .venv 和 .tools。安装后的命令从 PATH 查找外部工具，SDK 默认缓存在 ~/.cache/wheel-portal，可用 PORTAL_CACHE 改路径。

## Python 版本

宿主 Python 最低 3.10。目标版本用 `--python` 指定，可选 3.10、3.11、3.12、3.13 和 3.14，默认仍为 3.12。可用版本取决于目标 SDK 和项目依赖。Python 3.10 通过 tomli 读取项目配置。宿主与目标小版本不同时，工具会用 uv 创建临时的同版本宿主解释器，安装绑定库和项目声明的构建依赖，使 CMake 能匹配解释器与目标头文件。

```sh
./wheel-portable build examples/mixed --python 3.10 --target manylinux_2_28_x86_64
```

## 适用项目

支持以 scikit-build-core 和 CMake 构建的常规 CPython 扩展，包括 `nanobind_add_module`、`pybind11_add_module` 和 `python_add_library(... MODULE ... WITH_SOABI)`。同一个 wheel 可以包含多个扩展。发行名、Python 导入路径和 CMake 目标名不必相同。

- 项目根目录提供 CMakeLists.txt 和 pyproject.toml，后者声明静态 project.name 和 project.version。绑定使用常规 CPython ABI，源码和依赖可交叉编译。
- 构建用宿主 Python 环境。nanobind 和 pybind11 已包含在工具依赖中，项目额外的构建依赖也要装在同一环境。geobuf-cpp 需要 cubao-headers，仓库开发环境可用 `uv pip install -e '.[geobuf]'`，独立安装可用 `uv tool install --python 3.12 '.[geobuf]'`。
- 原生 wheel 决定打包布局。工具保留纯 Python 模块、数据、存根和元数据，按文件名匹配目标扩展及随包可执行文件。找不到对应产物或目标重名会报错。原生模板应来自同一份源码，且包含完整的 Python 包。
- 默认关闭 BUILD_EXAMPLES 和 BUILD_TESTS，保留项目正常构建的模块和工具。暂不支持 abi3、同名扩展分布在不同子目录、需要额外打包的第三方动态库、依赖目标解释器运行的生成步骤。复杂的 scikit-build 自定义配置不会自动转成目标 CMake 参数。

### 两种绑定放在同一个 wheel

[examples/mixed](examples/mixed) 的发行名是 portal-example，导入包为 coords。它同时使用 nanobind 实现 _north，使用 pybind11 实现 _east。

```sh
./wheel-portable build examples/mixed --target manylinux_2_28_x86_64
./verify.sh wheelhouse/portal_example-*manylinux_2_28_x86_64.whl examples/mixed
```

### geobuf-cpp

```sh
uv pip install -e '.[geobuf]'
./wheel-portable build ../geobuf-cpp \
    --target manylinux_2_28_x86_64 --target manylinux_2_28_aarch64
./verify.sh wheelhouse/pybind11_geobuf-*manylinux_2_28_x86_64.whl ../geobuf-cpp
```

混合示例已在 3.10 和 3.12 宿主上分别生成 cp310 wheel，并在 Linux x86_64 Python 3.10 实际调用两个扩展。验证脚本在容器里复制测试目录和数据，允许测试写入临时文件。宿主源码始终只读。

## 输入、输出和重复构建

以下命令任选一种，假设 dist 中有同一次发布的 sdist 和一个原生 wheel。

```sh
# 源码目录
wheel-portable build ./notshapely --target manylinux_2_28_x86_64 -o ./artifacts

# sdist（也可用带 pyproject.toml 的 .tgz 或 .zip 源码包）
wheel-portable build dist/notshapely-0.2.0.tar.gz \
  --target manylinux_2_28_x86_64 --target manylinux_2_28_aarch64 \
  --output-dir ./artifacts

# wheel 提供元数据和存根，自动查找同目录同版本的 sdist
wheel-portable build dist/notshapely-0.2.0-cp312-cp312-macosx_27_0_arm64.whl \
  --target musllinux_1_2_x86_64 --out ./artifacts

# 源码在别处时，显式指定目录或源码归档
wheel-portable build dist/notshapely-0.2.0-cp312-cp312-macosx_27_0_arm64.whl \
  --source ./notshapely --target manylinux_2_28_x86_64 -o ./artifacts --force
```

- 普通二进制 wheel 没有 C++ 源码。以 .whl 为入口时，优先使用 --source，否则按 .tar.gz、.tgz、.zip 的顺序查找同目录的包名-版本归档。缺少源码且有待构建目标时会报错。工具不会直接给已有二进制换平台标签。
- 源码归档可直接包含项目文件，或包含一个顶层项目目录。仅使用可信来源，原生构建会运行项目脚本。tar 包只接受目录和普通文件。
- `-o`、`--out` 和 `--output-dir` 等价，默认写入当前工作目录下的 wheelhouse，自动创建缺失目录。构建通过静态检查后才原子替换对应文件。
- **默认按完整输出文件名跳过**。重复目标只处理一次。全部命中时不构建宿主 wheel、不下载目标 SDK、不运行 CMake。部分命中时只编译缺失目标。源码包入口仍需解包读取项目版本。
- 这是 wheel 级复用，每次实际编译仍使用临时目录。工具不比较源码时间、内容或编译参数，也不自动校验已有文件。同版本修改源码、更新工具链或怀疑文件损坏时，请加 `--force`，或使用新输出目录。可用 `wheel-portable audit artifacts/*.whl` 单独检查。

## 本地开发与复现

本机已配好忽略提交的 .venv 和 .tools，直接从第二段开始。新 checkout 需要 uv、rustup、cargo-portable 0.7.3、LLVM 的 clang/llvm-ar/llvm-ranlib，以及 macOS Command Line Tools。把工具加入 PATH。项目固定使用 CMake 3.31 系列，以避免本机 CMake 4 默认选择不兼容的 SDK。脚本也会查找 Homebrew ARM64 的 LLVM。

```sh
uv venv --python 3.12
uv pip install -e .
rustup target add x86_64-unknown-linux-gnu aarch64-unknown-linux-gnu x86_64-unknown-linux-musl
```

```sh
./wheel-portable doctor
./wheel-portable sdk fetch --target manylinux_2_28_x86_64
./wheel-portable probe --target manylinux_2_28_x86_64
./wheel-portable build ../notshapely --python 3.12 \
  --target manylinux_2_28_x86_64 --target manylinux_2_28_aarch64 \
  --target manylinux_2_17_x86_64 --target manylinux_2_17_aarch64 \
  --target musllinux_1_2_x86_64 \
  --target macosx_11_0_arm64 --target macosx_11_0_x86_64
./wheel-portable audit wheelhouse/notshapely-*.whl
.venv/bin/python -m unittest
./verify.sh wheelhouse/notshapely-*manylinux_2_28_x86_64.whl ../notshapely
```

构建失败时已完成的目标保留。仅在信任源码时运行构建。verify.sh 根据 Linux wheel 的 CPython 标签选择解释器，可用 IMAGE 指定验证镜像。可将测试依赖放入 wheelhouse/deps 并设置 PIP_NO_INDEX=1。

## 构建路径

1. uv 将 python-build-standalone 安装到 PORTAL_CACHE，仓库启动脚本默认使用 .tools/sdk。从目标头文件和 _sysconfigdata 的字面量配置核对 SOABI / EXT_SUFFIX，不执行目标代码。cargo-portable 下载慢时可用 CARGO_PORTABLE_DATA 指向含 linux、libcxx 数据包的目录，保留上游哈希校验。
2. 对临时源码副本执行原生 scikit-build-core 构建，取得打包布局、元数据、许可证及可选存根。可传 --native-wheel 跳过这一步，须由同一份源码生成，工具只核对包名和版本。
3. 在临时副本中运行项目自己的 CMake 配置，传入目标 Python 头文件、SOABI 和扩展后缀，递归收集目标产物。宿主解释器负责构建工具。Linux 用 cargo portable c++ wrapper，macOS 用 Apple Clang 和 -arch。ARM64 Linux 纯 C++ 目标提供弱、隐藏的展开函数，处理 0.7.3 的 compiler_builtins 对 rust_eh_personality 的引用。不能直接用于含 Rust 代码的模块。
4. 替换模板中的扩展和随包程序，更新 WHEEL 标签并重算 RECORD。检查架构、模块入口、后缀、Linux 依赖和 GLIBC 上限，或 Mach-O 部署版本。静态预检不能替代 auditwheel 和真实 import。

## 实验记录

2026-12-19，notshapely 0.2.0 (6f564ea)，macOS ARM64 宿主，CPython 3.12.10，目标 SDK 3.12.14，nanobind 3.1.0。Rust 1.98.1 的 LLVM 与内置 Clang 不匹配，Linux 使用 Homebrew Clang 20。rust-lld 不识别本机 SDK 的 libSystem.tbd 中的架构，因此 macOS 路径使用系统 Apple Clang 21。

| CPython 3.12 产物 | 验证环境 | pytest |
|---|---|---|
| manylinux 2.17、2.28 x86_64 | manylinux 2.28 x86_64 容器，auditwheel show 均判定兼容 2.17 | 各 6051 通过，25 跳过 |
| manylinux 2.17、2.28 aarch64 | Python 3.12 slim ARM64 容器 | 各 6051 通过，25 跳过 |
| musllinux 1.2 x86_64 | Python 3.12 Alpine x86_64 容器 | 6051 通过，25 跳过 |
| macOS 11 ARM64 | 当前 Mac | 6051 通过，25 跳过 |
| macOS 11 x86_64 | Mach-O 静态检查，宿主不能启动 Intel Python | 未运行 |

最小 Linux x86_64 模块还验证了 std::thread、字符串返回和 C++ 异常转换。首轮发现原生模板缺少 Python 源文件以及 ARM64 未解析符号，补齐后重新打包或重编并测试。未在 glibc 2.17 或 macOS 11 本机测试，不保证依赖包也支持相同最低系统。未做性能基准、abi3 或 3.13/3.14 验证。

泛化后使用 CPython 3.12 复测。geobuf-cpp 0.2.6 (7949fec) 的 manylinux 2.28 x86_64 和 ARM64 各通过 54 项，包含扩展及 pbf_decoder 可执行文件。notshapely 的 manylinux 2.28 x86_64 通过 6051 项，跳过 25 项。混合示例在 Linux x86_64 和 macOS ARM64 上均成功导入并调用两个扩展。上表其余目标为泛化前的验证记录。

Windows MSVC 尚未实现，本机无已授权 SDK。未替换上游 CI，未上传 PyPI。

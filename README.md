# wheel-portal

在 Apple Silicon Mac 上把 notshapely 的 nanobind 扩展编译成 Linux 和 macOS wheel。Linux 由 cargo-portable 提供编译、链接和 C++ runtime。构建阶段只运行宿主 Python，Docker 仅用于验证 Linux 产物。

## 复现

本机已配好忽略提交的 .venv 和 .tools，直接从第二段开始。新 checkout 需要 uv、rustup、cargo-portable 0.7.3、LLVM 的 clang/llvm-ar/llvm-ranlib，以及 macOS Command Line Tools。把工具加入 PATH。脚本也会查找 Homebrew ARM64 的 LLVM。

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

每个目标独立使用临时构建目录。通过检查后写入 wheelhouse，可用 --out 覆盖。构建失败时已完成的目标保留。仅在信任源码时运行构建。verify.sh 适用于 CPython 3.12 Linux，可用 IMAGE 指定验证镜像。可将测试依赖放入 wheelhouse/deps 并设置 PIP_NO_INDEX=1。

## 构建路径

1. uv 将 python-build-standalone 安装到 PORTAL_CACHE，仓库启动脚本默认使用 .tools/sdk。从目标头文件和 _sysconfigdata 的字面量配置核对 SOABI / EXT_SUFFIX，不执行目标代码。cargo-portable 下载慢时可用 CARGO_PORTABLE_DATA 指向含 linux、libcxx 数据包的目录，保留上游哈希校验。
2. 对临时源码副本执行原生 scikit-build-core 构建，取得元数据、许可证和两份 .pyi。可传 --native-wheel 跳过这一步，须由同一份源码生成，工具只核对包名和版本。
3. 读取 notshapely 的 CMake 模块定义，导入独立的目标 Python::Module，宿主解释器只负责构建工具。Linux 用 cargo portable c++ wrapper，macOS 用 Apple Clang 和 -arch。ARM64 Linux 纯 C++ 目标提供弱、隐藏的展开函数，处理 0.7.3 的 compiler_builtins 对 rust_eh_personality 的引用。不能直接用于含 Rust 代码的模块。
4. 重新装入源码中的 Python 文件、教程和目标扩展，更新 WHEEL 标签并重算 RECORD。检查架构、模块入口、后缀、存根、Linux 依赖和 GLIBC 上限，或 Mach-O 部署版本。静态预检不能替代 auditwheel 和真实 import。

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

当前适配器依赖 notshapely 的 CMake 布局，其他项目需单独适配。Windows MSVC 尚未实现，本机无已授权 SDK。未替换上游 CI，未上传 PyPI。

# Working on wheel-portable

Use English for repository documentation, comments, CLI messages, examples,
and commit messages. Use `wheel-portable` for the distribution and CLI,
and `wheel_portable` for the Python module.

## Development

- Read [README.md](README.md) for setup and target prerequisites. [PYPI.md](PYPI.md)
  supplies the package description on PyPI.
- Use `uv venv --python 3.12` and `uv pip install -e .` for local development.
  Keep the CLI compatible with Python 3.10 and later.
- Keep project-specific assumptions out of the build and audit paths in
  `wheel_portable.py`. Use [examples/mixed](examples/mixed) to exercise multiple
  modules whose distribution and import names differ.

## Verification

Run `.venv/bin/python -m unittest`. Some tests use local wheels and skip
when those artifacts are absent. For build changes, force a fresh example
build so an existing output cannot hide a regression.

```sh
./wheel-portable build examples/mixed --target manylinux_2_28_x86_64 --force
./wheel-portable audit wheelhouse/wheel_portable_example-*-cp312-cp312-manylinux_2_28_x86_64.whl
./verify.sh wheelhouse/wheel_portable_example-*-cp312-cp312-manylinux_2_28_x86_64.whl examples/mixed
```

The last command requires Docker. Report static checks and runtime tests
separately, including any targets that could not run.

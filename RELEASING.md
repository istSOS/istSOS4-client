# Releasing a new version

Steps to build `istsos4-client` and publish a new version to PyPI.
Run them from the repo root with the project venv active:

```bash
source .venv/bin/activate
pip install -e ".[dev]" build twine
```

## 1. Bump the version

The version is written in two places. Change both to the same value:

- `pyproject.toml`: `version = "0.5.0"`
- `src/istsos4_client/__init__.py`: `__version__ = "0.5.0"`

Use `0.x.y`: raise `y` for fixes and additions, raise `x` for breaking changes.

## 2. Update the changelog

Add a section on top of `CHANGELOG.md` with the new version and what
changed (`Added`, `Changed`, `Fixed`, `Breaking changes`).
Update `README.md` if a signature or option changed.

## 3. Check

```bash
ruff check
pytest
```

## 4. Build

```bash
rm -rf dist
python -m build
```

This writes a wheel and a source archive to `dist/`.

### Optional: check the wheel in a clean environment

Install the built wheel in a throwaway environment and print its version.
It should match the version you are releasing.

With `venv`:

```bash
python -m venv /tmp/check-env
/tmp/check-env/bin/pip install dist/*.whl
/tmp/check-env/bin/python -c "import istsos4_client; print(istsos4_client.__version__)"
rm -rf /tmp/check-env
```

Or with virtualenvwrapper:

```bash
mkvirtualenv check-env
pip install dist/*.whl
python -c "import istsos4_client; print(istsos4_client.__version__)"
deactivate
rmvirtualenv check-env
```

## 5. Commit and tag

```bash
git add -A
git commit -m "Release 0.5.0"
git tag v0.5.0
git push origin main --tags
```

## 6. Publish

Test on TestPyPI first if unsure:

```bash
twine upload --repository testpypi dist/*
```

Then publish to PyPI:

```bash
twine upload dist/*
```

`twine` asks for an API token (user `__token__`). It can also read it from
`~/.pypirc` or the `TWINE_PASSWORD` environment variable. Never commit it.
A version number can be uploaded only once. To fix a bad release, bump
the version and release again.

## Updating an installed client

Users get the new version with:

```bash
pip install --upgrade istsos4-client
```

## Installing from the repository before a release

To try a version that is not on PyPI yet, build it from a checkout and
install the wheel in the environment that uses the client:

```bash
git clone https://github.com/istSOS/istSOS4-client.git
cd istSOS4-client
pip install build
python -m build
pip install --force-reinstall dist/istsos4_client-0.5.0-py3-none-any.whl
python -c "import istsos4_client; print(istsos4_client.__version__)"
```

Or install straight from the checkout without building a wheel:

```bash
pip install .
```

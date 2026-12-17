# pylog

`pylog` is a small, local Markdown journal organized by projects. The command is
`log`; it stores logs under `~/.local/share/pylog/logs` by default.

## Requirements

- Python 3.12+
- [Nano](https://www.nano-editor.org/) for editing
- `batcat` or `bat` for viewing

Only the Python standard library is used.

## Install

### With pipx

After pushing this repository to GitHub (or another Git host), install it with:

```sh
pipx install git+https://github.com/YOUR-USER/YOUR-REPOSITORY.git
```

For a local checkout, use:

```sh
pipx install .
```

If `pipx` is not yet on your system, install it using your distribution's
package manager or Python installation method, then run `pipx ensurepath`.

The package exposes the `log` command and has no third-party runtime
dependencies.

### Direct user-local installation

The repository also includes a direct installer:

```sh
./install.sh
```

The installer places the executable at `~/.local/bin/log` and does not change
existing logs or Nano configuration. Add `~/.local/bin` to `PATH` if needed.

## Usage

```sh
log select projectA
log
log cat
log list
log config
```

The first run creates `~/.local/share/pylog/config.txt`, whose single line is
the absolute logs directory. The selected project is persisted in
`~/.local/share/pylog/current.txt`. Set `EDITOR` to use an explicitly chosen
editor; Nano is the default.

`log config` prints the active application paths, selected project, editor, and
viewer configuration without changing anything.

Notes are edited in `pylog.log.tmp`, shifted down two Markdown heading levels,
timestamped, and appended to `pylog.log`. Failed editor runs preserve the
temporary file for recovery.

## Tests

```sh
python3 -m unittest discover -s tests -v
```

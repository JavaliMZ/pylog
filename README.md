# pylog

`pylog` is a small, local Markdown journal organized by projects. It stores logs
under `~/.local/share/pylog/logs` by default.

## Requirements

- Python 3.12+
- [Nano](https://www.nano-editor.org/) for editing
- `batcat` or `bat` for viewing

Only the Python standard library is used.

## Install

### With pipx

Install directly from the GitHub repository:

```sh
pipx install git+https://github.com/JavaliMZ/pylog.git
```

After a new version is pushed to GitHub, update an existing installation with:

```sh
pipx upgrade pylog
```

The version in `pyproject.toml` must be incremented for each release so pipx
can detect the update. If the package was installed from a different source,
reinstall it from GitHub with:

```sh
pipx install --force git+https://github.com/JavaliMZ/pylog.git
```

For a local checkout, use:

```sh
pipx install .
```

If `pipx` is not yet on your system, install it using your distribution's
package manager or Python installation method, then run `pipx ensurepath`.

The package exposes the `pylog` command and has no third-party runtime
dependencies.

## Usage

```sh
pylog select projectA
pylog select
pylog
pylog cat
pylog list
pylog config
```

The first run creates `~/.local/share/pylog/config.txt`, whose single line is
the absolute logs directory. The selected project is persisted in
`~/.local/share/pylog/current.txt`. Set `EDITOR` to use an explicitly chosen
editor; Nano is the default.

`pylog config` prints the active application paths, selected project, editor, and
viewer configuration without changing anything.

Notes are edited in `pylog.md.tmp`, shifted down one Markdown heading level,
given a title and timestamp, and appended to `pylog.md`. Failed editor runs preserve the
temporary file for recovery.

When editing a new note, the temporary file shows the project title, the most recent
level-two subtitle, and a separator for reference. Unchanged reference lines are not
saved again. If no new title is written, only the timestamp identifies the new
entry; edited reference lines are saved with the entry.

Use `pylog select PROJECT` to select or create a project directly. Running
`pylog select` without a project name opens a keyboard menu for the five most
recently selected projects. Use the Up/Down arrow keys and Enter to choose;
press Esc to leave the menu and print the complete project list. Press Q to
cancel. You can then copy a project name into `pylog select PROJECT`, or create
a new project with that same command.

## Tests

```sh
python3 -m unittest discover -s tests -v
```

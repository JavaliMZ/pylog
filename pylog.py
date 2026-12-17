#!/usr/bin/env python3
"""A minimal project-oriented Markdown journal."""

from __future__ import annotations

import argparse
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Sequence


APP_NAME = "pylog"
CONFIG_FILENAME = "config.txt"
CURRENT_FILENAME = "current.txt"
DEFAULT_LOGS_DIR_NAME = "logs"
LOG_FILENAME = "pylog.log"
TEMP_FILENAME = "pylog.log.tmp"
HEADING_RE = re.compile(r"^(?P<indent> {0,3})(?P<marks>#{1,6})(?P<spacing>\s+)(?P<text>.*?)(?P<trailing>\s*)$")


class PylogError(Exception):
    """An expected, user-facing application error."""


def app_directory() -> Path:
    return Path.home() / ".local" / "share" / APP_NAME


def config_path() -> Path:
    return app_directory() / CONFIG_FILENAME


def current_path() -> Path:
    return app_directory() / CURRENT_FILENAME


def default_logs_directory() -> Path:
    return app_directory() / DEFAULT_LOGS_DIR_NAME


def load_config() -> Path:
    """Create and load the absolute path to the configured logs directory."""
    path = config_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            logs_directory = default_logs_directory().resolve()
            path.write_text(f"{logs_directory}\n", encoding="utf-8")
        raw_lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise PylogError(f"Unable to read or create configuration: {exc}") from exc

    if len(raw_lines) != 1 or not raw_lines[0].strip():
        raise PylogError(f"Invalid configuration file: {path}")
    logs_directory = Path(raw_lines[0].strip())
    if not logs_directory.is_absolute():
        raise PylogError("Invalid configuration: the logs path must be absolute.")
    try:
        logs_directory.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise PylogError(f"Unable to create logs directory: {exc}") from exc
    return logs_directory


def validate_project_name(name: str) -> str:
    if (
        not name
        or name in {".", ".."}
        or "\x00" in name
        or "/" in name
        or "\\" in name
        or Path(name).name != name
    ):
        raise PylogError(f"Invalid project name: {name!r}")
    return name


def get_current_project() -> str | None:
    path = current_path()
    try:
        if not path.exists():
            return None
        name = path.read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise PylogError(f"Unable to read current project: {exc}") from exc
    if not name:
        return None
    try:
        return validate_project_name(name)
    except PylogError as exc:
        raise PylogError("Invalid current project selection.") from exc


def selected_project_directory() -> tuple[Path, str]:
    logs_directory = load_config()
    project = get_current_project()
    if project is None:
        raise PylogError("No project selected. Use: pylog select PROJECT")
    directory = logs_directory / project
    if directory.is_symlink() or not directory.is_dir():
        raise PylogError(f"Selected project does not exist: {project}")
    return directory, project


def select_project(name: str) -> None:
    name = validate_project_name(name)
    logs_directory = load_config()
    project_directory = logs_directory / name
    try:
        if project_directory.is_symlink():
            raise PylogError(f"Invalid project directory: {name!r}")
        project_directory.mkdir(parents=False, exist_ok=True)
        (project_directory / LOG_FILENAME).touch(exist_ok=True)
        app_directory().mkdir(parents=True, exist_ok=True)
        current_path().write_text(f"{name}\n", encoding="utf-8")
    except OSError as exc:
        raise PylogError(f"Unable to select project {name!r}: {exc}") from exc
    print(f"Selected project: {name}")


def list_projects() -> list[str]:
    logs_directory = load_config()
    try:
        return sorted(item.name for item in logs_directory.iterdir() if item.is_dir() and not item.is_symlink())
    except OSError as exc:
        raise PylogError(f"Unable to list projects: {exc}") from exc


def adjust_headings(text: str) -> str:
    """Shift ATX Markdown headings two levels, except inside fenced code."""
    output: list[str] = []
    fence: str | None = None
    for line in text.splitlines(keepends=True):
        content = line.rstrip("\r\n")
        newline = line[len(content):]
        fence_match = re.match(r"^ {0,3}(`{3,}|~{3,})", content)
        if fence is not None:
            output.append(line)
            if fence_match and fence_match.group(1)[0] == fence[0] and len(fence_match.group(1)) >= len(fence):
                fence = None
            continue
        if fence_match:
            fence = fence_match.group(1)
            output.append(line)
            continue
        match = HEADING_RE.match(content)
        if match:
            level = min(6, len(match.group("marks")) + 2)
            content = (
                f"{match.group('indent')}{'#' * level}{match.group('spacing')}"
                f"{match.group('text')}{match.group('trailing')}"
            )
            output.append(content + newline)
        else:
            output.append(line)
    return "".join(output)


def process_markdown(text: str) -> str:
    """Process user Markdown before it is added to the permanent log."""
    return adjust_headings(text)


def timestamp() -> str:
    return datetime.now().strftime("%Y-%m-%d - %H:%M:%S")


def append_entry(log_file: Path, project: str, text: str, entry_timestamp: str | None = None) -> None:
    processed = process_markdown(text).strip()
    if not processed:
        return
    try:
        existing = log_file.read_text(encoding="utf-8") if log_file.exists() else ""
        heading = entry_timestamp or timestamp()
        entry = f"## {heading}\n\n{processed}\n"
        if existing:
            new_content = existing.rstrip() + "\n\n" + entry
        else:
            new_content = f"# {project}\n\n{entry}"
        log_file.parent.mkdir(parents=True, exist_ok=True)
        temporary_name: str | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=log_file.parent, prefix=f".{log_file.name}.", delete=False
            ) as output:
                temporary_name = output.name
                output.write(new_content)
                output.flush()
                os.fsync(output.fileno())
            os.replace(temporary_name, log_file)
            temporary_name = None
        finally:
            if temporary_name is not None:
                try:
                    Path(temporary_name).unlink()
                except OSError:
                    pass
    except OSError as exc:
        raise PylogError(f"Unable to read or write log file: {exc}") from exc


def find_editor() -> list[str]:
    configured = os.environ.get("EDITOR")
    command = shlex.split(configured) if configured else ["nano"]
    if not command or shutil.which(command[0]) is None:
        raise PylogError(f"Editor not found: {command[0] if command else 'nano'}")
    return command


def markdown_syntax_available() -> bool:
    candidates = (
        Path("/usr/share/nano/markdown.nanorc"),
        Path("/usr/local/share/nano/markdown.nanorc"),
        Path.home() / ".nano" / "markdown.nanorc",
    )
    return any(path.is_file() for path in candidates)


def open_editor(temp_file: Path) -> int:
    command = find_editor()
    executable = Path(command[0]).name
    if executable == "nano":
        if markdown_syntax_available():
            command.extend(["--syntax=markdown"])
        else:
            print("Warning: Nano Markdown syntax definition was not found; continuing without highlighting.", file=sys.stderr)
    command.append(str(temp_file))
    try:
        result = subprocess.run(command)
    except OSError as exc:
        raise PylogError(f"Unable to start editor: {exc}") from exc
    return result.returncode


def open_note() -> None:
    project_directory, project = selected_project_directory()
    log_file = project_directory / LOG_FILENAME
    temp_file = project_directory / TEMP_FILENAME
    try:
        if temp_file.exists():
            print("Warning: recovering existing temporary content.", file=sys.stderr)
        else:
            temp_file.touch()
    except OSError as exc:
        raise PylogError(f"Unable to create temporary file: {exc}") from exc

    return_code = open_editor(temp_file)
    if return_code != 0:
        raise PylogError(f"Editor exited unsuccessfully with status {return_code}; temporary content was preserved.")
    try:
        content = temp_file.read_text(encoding="utf-8")
    except OSError as exc:
        raise PylogError(f"Unable to read temporary file: {exc}") from exc
    if not content.strip():
        try:
            temp_file.unlink()
        except OSError as exc:
            raise PylogError(f"Unable to remove empty temporary file: {exc}") from exc
        return
    append_entry(log_file, project, content)
    try:
        temp_file.unlink()
    except OSError as exc:
        raise PylogError(f"Entry was saved, but temporary file could not be removed: {exc}") from exc


def find_viewer() -> str | None:
    return shutil.which("batcat") or shutil.which("bat")


def show_config() -> None:
    """Print the active paths and external-program configuration."""
    logs_directory = load_config()
    project = get_current_project()
    project_directory = logs_directory / project if project else None
    viewer = find_viewer()
    configured_editor = os.environ.get("EDITOR")

    print(f"Application directory: {app_directory()}")
    print(f"Configuration file: {config_path()}")
    print(f"Current project file: {current_path()}")
    print(f"Logs directory: {logs_directory}")
    print(f"Current project: {project or '(none)'}")
    print(f"Project directory: {project_directory or '(none)'}")
    print(f"Log file: {project_directory / LOG_FILENAME if project_directory else '(none)'}")
    print(f"Temporary file: {project_directory / TEMP_FILENAME if project_directory else '(none)'}")
    print(f"Editor: {configured_editor or 'nano (default)'}")
    print(f"Viewer: {viewer or 'batcat or bat (not installed)'}")


def show_log() -> int:
    project_directory, _ = selected_project_directory()
    viewer = find_viewer()
    if viewer is None:
        print("Error: batcat or bat is required to display logs.", file=sys.stderr)
        print("Please install bat.", file=sys.stderr)
        return 1
    try:
        result = subprocess.run(
            [viewer, "--language", "markdown", "--paging=auto", "--style=numbers", str(project_directory / LOG_FILENAME)]
        )
    except OSError as exc:
        raise PylogError(f"Unable to start viewer: {exc}") from exc
    return result.returncode


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="pylog", description="Record timestamped Markdown notes by project.")
    subparsers = parser.add_subparsers(dest="command")
    select_parser = subparsers.add_parser("select", help="select a project")
    select_parser.add_argument("project")
    subparsers.add_parser("cat", help="display the current project log")
    subparsers.add_parser("config", help="show active configuration and paths")
    subparsers.add_parser("list", help="list projects")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command is None:
            open_note()
            return 0
        if args.command == "select":
            select_project(args.project)
            return 0
        if args.command == "cat":
            return show_log()
        if args.command == "config":
            show_config()
            return 0
        if args.command == "list":
            print("\n".join(list_projects()))
            return 0
        raise PylogError("Invalid command usage.")
    except PylogError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

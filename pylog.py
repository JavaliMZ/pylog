#!/usr/bin/env python3
"""A small, project-oriented Markdown journal."""

from __future__ import annotations

import argparse
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable, Sequence


APP_NAME = "pylog"
CONFIG_FILENAME = "config.txt"
CURRENT_FILENAME = "current.txt"
RECENT_FILENAME = "recent.txt"
MAX_RECENT_PROJECTS = 5
DEFAULT_LOGS_DIR_NAME = "logs"
LOG_FILENAME = "pylog.md"
TEMP_FILENAME = "pylog.md.tmp"
EDITOR_SEPARATOR = "---------------------------------------"
HEADING_RE = re.compile(
    r"^(?P<indent> {0,3})(?P<marks>#{1,6})(?P<spacing>\s+)(?P<text>.*?)(?P<trailing>\s*)$"
)


class PylogError(Exception):
    """An expected, user-facing application error."""


@dataclass(frozen=True, slots=True)
class AppPaths:
    """All paths owned by one pylog installation."""

    root: Path

    @classmethod
    def from_home(cls, home: Path | None = None) -> "AppPaths":
        return cls((home or Path.home()) / ".local" / "share" / APP_NAME)

    @property
    def config(self) -> Path:
        return self.root / CONFIG_FILENAME

    @property
    def current(self) -> Path:
        return self.root / CURRENT_FILENAME

    @property
    def default_logs(self) -> Path:
        return self.root / DEFAULT_LOGS_DIR_NAME


class ConfigStore:
    """Creates and validates the single-line logs-directory configuration."""

    def __init__(self, paths: AppPaths) -> None:
        self.paths = paths

    def load_logs_directory(self) -> Path:
        try:
            self.paths.root.mkdir(parents=True, exist_ok=True)
            if not self.paths.config.exists():
                self.paths.config.write_text(
                    f"{self.paths.default_logs.resolve()}\n", encoding="utf-8"
                )
            lines = self.paths.config.read_text(encoding="utf-8").splitlines()
        except OSError as exc:
            raise PylogError(f"Unable to read or create configuration: {exc}") from exc

        if len(lines) != 1 or not lines[0].strip():
            raise PylogError(f"Invalid configuration file: {self.paths.config}")
        logs_directory = Path(lines[0].strip())
        if not logs_directory.is_absolute():
            raise PylogError("Invalid configuration: the logs path must be absolute.")
        try:
            logs_directory.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise PylogError(f"Unable to create logs directory: {exc}") from exc
        return logs_directory


class ProjectName:
    """Validates project names before they are used as path components."""

    @staticmethod
    def validate(name: str) -> str:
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


class ProjectStore:
    """Persists project directories and the selected project name."""

    def __init__(self, config: ConfigStore) -> None:
        self.config = config

    def current_name(self) -> str | None:
        try:
            if not self.config.paths.current.exists():
                return None
            name = self.config.paths.current.read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise PylogError(f"Unable to read current project: {exc}") from exc
        if not name:
            return None
        try:
            return ProjectName.validate(name)
        except PylogError as exc:
            raise PylogError("Invalid current project selection.") from exc

    def select(self, name: str) -> None:
        name = ProjectName.validate(name)
        logs_directory = self.config.load_logs_directory()
        project_directory = logs_directory / name
        try:
            if project_directory.is_symlink():
                raise PylogError(f"Invalid project directory: {name!r}")
            project_directory.mkdir(parents=False, exist_ok=True)
            (project_directory / LOG_FILENAME).touch(exist_ok=True)
            self.config.paths.current.write_text(f"{name}\n", encoding="utf-8")
            self._record_recent(name)
        except OSError as exc:
            raise PylogError(f"Unable to select project {name!r}: {exc}") from exc
        print(f"Selected project: {name}")

    def recent_names(self) -> list[str]:
        """Return existing projects ordered from most to least recently used."""
        try:
            if not self.config.paths.root.exists():
                return []
            recent = self.config.paths.root.joinpath(RECENT_FILENAME)
            if not recent.exists():
                return []
            names = recent.read_text(encoding="utf-8").splitlines()
            available = set(self.names())
        except OSError as exc:
            raise PylogError(f"Unable to read recent projects: {exc}") from exc

        result: list[str] = []
        for name in names:
            try:
                valid_name = ProjectName.validate(name.strip())
            except PylogError:
                continue
            if valid_name in available and valid_name not in result:
                result.append(valid_name)
        return result[:MAX_RECENT_PROJECTS]

    def _record_recent(self, name: str) -> None:
        recent_path = self.config.paths.root / RECENT_FILENAME
        try:
            previous = recent_path.read_text(encoding="utf-8").splitlines() if recent_path.exists() else []
            ordered = [name] + [item for item in previous if item != name]
            recent_path.write_text(
                "\n".join(ordered[:MAX_RECENT_PROJECTS]) + "\n", encoding="utf-8"
            )
        except OSError as exc:
            raise PylogError(f"Unable to save recent projects: {exc}") from exc

    def require_current(self) -> tuple[Path, str]:
        logs_directory = self.config.load_logs_directory()
        project = self.current_name()
        if project is None:
            raise PylogError("No project selected. Use: pylog select PROJECT")
        directory = logs_directory / project
        if directory.is_symlink() or not directory.is_dir():
            raise PylogError(f"Selected project does not exist: {project}")
        return directory, project

    def names(self) -> list[str]:
        logs_directory = self.config.load_logs_directory()
        try:
            return sorted(
                item.name
                for item in logs_directory.iterdir()
                if item.is_dir() and not item.is_symlink()
            )
        except OSError as exc:
            raise PylogError(f"Unable to list projects: {exc}") from exc


class InteractiveProjectSelector:
    """Selects one of the recent projects using terminal arrow keys."""

    UP = "up"
    DOWN = "down"
    ENTER = "enter"
    ESCAPE = "escape"
    CANCEL = "cancel"

    def __init__(self, projects: ProjectStore, stdin: object | None = None, stdout: object | None = None) -> None:
        self.projects = projects
        self.stdin = stdin or sys.stdin
        self.stdout = stdout or sys.stdout
        self.console = Console(self.stdout)

    def choose(self) -> str | None:
        recent = self.projects.recent_names()
        if not recent:
            raise PylogError("No recent projects. Use: pylog select PROJECT")
        if not self._is_terminal():
            raise PylogError("Interactive selection requires a terminal. Use: pylog select PROJECT")

        index = 0
        self._render(recent, index, initial=True)
        try:
            while True:
                key = self._read_key()
                if key == self.ENTER:
                    self._write("\n")
                    return recent[index]
                if key == self.ESCAPE:
                    self._write("\n")
                    return None
                if key == self.CANCEL:
                    self._write("\n")
                    raise PylogError("Project selection cancelled.")
                if key == self.UP:
                    index = (index - 1) % len(recent)
                elif key == self.DOWN:
                    index = (index + 1) % len(recent)
                else:
                    continue
                self._render(recent, index)
        finally:
            self._restore_terminal()

    def _is_terminal(self) -> bool:
        return bool(
            getattr(self.stdin, "isatty", lambda: False)()
            and getattr(self.stdout, "isatty", lambda: False)()
        )

    def _render(self, projects: list[str], selected: int, initial: bool = False) -> None:
        if initial:
            self._write(
                self.console.style("Recent projects", self.console.BOLD, self.console.CYAN)
                + "\n"
            )
        else:
            self._write(f"\033[{len(projects) + 1}A")
        for position, project in enumerate(projects):
            marker = "❯" if position == selected else " "
            line = f"{marker} {position + 1}. {project}"
            if position == selected:
                line = self.console.style(line, self.console.BOLD, self.console.GREEN)
            self._write(f"\r\033[2K{line}\n")
        self._write(
            self.console.style(
                "Use ↑/↓ and Enter to select, Esc to show all, Q to cancel.",
                self.console.DIM,
            )
            + "\n"
        )

    def _read_key(self) -> str:
        import os
        import select
        import termios
        import tty

        file_descriptor = self.stdin.fileno()
        previous_settings = termios.tcgetattr(file_descriptor)
        try:
            tty.setcbreak(file_descriptor)
            # Read directly from the descriptor. Using TextIOWrapper.read()
            # can buffer the remainder of an escape sequence, making the
            # arrow's initial ESC byte look like a cancellation.
            first = os.read(file_descriptor, 1)
            if first in {b"\n", b"\r"}:
                return self.ENTER
            if first in {b"q", b"Q", b"\x1b"}:
                if first == b"\x1b":
                    ready, _, _ = select.select([file_descriptor], [], [], 0.1)
                    if not ready:
                        return self.ESCAPE
                    return self._decode_escape(os.read(file_descriptor, 2))
                return self.CANCEL
            return ""
        finally:
            termios.tcsetattr(file_descriptor, termios.TCSADRAIN, previous_settings)

    @classmethod
    def _decode_escape(cls, sequence: bytes) -> str:
        return {b"[A": cls.UP, b"[B": cls.DOWN}.get(sequence, cls.CANCEL)

    def _restore_terminal(self) -> None:
        # _read_key restores terminal settings after every keypress. This hook
        # keeps cleanup explicit if key handling is later expanded.
        return None

    def _write(self, text: str) -> None:
        self.stdout.write(text)
        self.stdout.flush()


class ProjectListView:
    """Renders projects as a compact, copy-friendly numbered list."""

    def __init__(self, console: Console | None = None) -> None:
        self.console = console or Console()

    def render(self, projects: list[str], current: str | None) -> str:
        if not projects:
            return "\n".join(
                [
                    self.console.style("pylog projects", self.console.BOLD, self.console.CYAN),
                    "",
                    self.console.style(
                        "No projects found. Create one with: pylog select PROJECT",
                        self.console.DIM,
                    ),
                    "",
                ]
            )

        number_width = len(str(len(projects)))
        lines = [
            self.console.style(
                f"pylog projects ({len(projects)})",
                self.console.BOLD,
                self.console.CYAN,
            ),
            "",
        ]
        for number, name in enumerate(projects, start=1):
            is_current = name == current
            marker = "●" if is_current else " "
            status = self.console.style(" (current)", self.console.GREEN)
            line = f"  {marker} {number:>{number_width}}. {name}"
            if is_current:
                line = self.console.style(line, self.console.BOLD) + status
            lines.append(line)
        lines.append("")
        return "\n".join(lines)


class MarkdownService:
    """Transforms note Markdown and appends entries atomically."""

    def adjust_headings(self, text: str) -> str:
        output: list[str] = []
        fence: str | None = None
        for line in text.splitlines(keepends=True):
            content = line.rstrip("\r\n")
            newline = line[len(content) :]
            fence_match = re.match(r"^ {0,3}(`{3,}|~{3,})", content)
            if fence is not None:
                output.append(line)
                if (
                    fence_match
                    and fence_match.group(1)[0] == fence[0]
                    and len(fence_match.group(1)) >= len(fence)
                ):
                    fence = None
                continue
            if fence_match:
                fence = fence_match.group(1)
                output.append(line)
                continue
            match = HEADING_RE.match(content)
            if match:
                level = min(6, len(match.group("marks")) + 1)
                content = (
                    f"{match.group('indent')}{'#' * level}{match.group('spacing')}"
                    f"{match.group('text')}{match.group('trailing')}"
                )
                output.append(content + newline)
            else:
                output.append(line)
        return "".join(output)

    def process(self, text: str) -> str:
        return self.adjust_headings(text)

    def editor_template(self, log_file: Path, project: str) -> str:
        subtitle = self.latest_subtitle(log_file)
        reference = f"# {project}"
        if subtitle is not None:
            reference += f"\n\n{subtitle}"
        return f"{reference}\n\n{EDITOR_SEPARATOR}\n\n"

    def latest_subtitle(self, log_file: Path) -> str | None:
        if not log_file.exists():
            return None
        try:
            text = log_file.read_text(encoding="utf-8")
        except OSError as exc:
            raise PylogError(f"Unable to read log file: {exc}") from exc

        latest: str | None = None
        fence: str | None = None
        for line in text.splitlines():
            fence_match = re.match(r"^ {0,3}(`{3,}|~{3,})", line)
            if fence is not None:
                if (
                    fence_match
                    and fence_match.group(1)[0] == fence[0]
                    and len(fence_match.group(1)) >= len(fence)
                ):
                    fence = None
                continue
            if fence_match:
                fence = fence_match.group(1)
                continue
            match = HEADING_RE.match(line)
            if match and len(match.group("marks")) == 2:
                latest = line
        return latest

    def extract_editor_content(
        self, text: str, log_file: Path, project: str
    ) -> str:
        lines = text.splitlines()
        try:
            separator_index = next(
                index
                for index, line in enumerate(lines)
                if line.strip() == EDITOR_SEPARATOR
            )
        except StopIteration:
            return text

        body = "\n".join(lines[separator_index + 1:]).strip()
        return body

    def edited_subtitle(
        self, text: str, log_file: Path, project: str
    ) -> str | None:
        lines = text.splitlines()
        try:
            separator_index = next(
                index
                for index, line in enumerate(lines)
                if line.strip() == EDITOR_SEPARATOR
            )
        except StopIteration:
            return None

        subtitle_lines = [
            line
            for line in lines[:separator_index]
            if (match := HEADING_RE.match(line))
            and len(match.group("marks")) == 2
        ]
        current = self.latest_subtitle(log_file)
        if subtitle_lines and subtitle_lines[-1] != current:
            return subtitle_lines[-1]
        if current is None and subtitle_lines:
            return subtitle_lines[-1]
        return None

    def replace_latest_subtitle(self, log_file: Path, subtitle: str) -> None:
        try:
            lines = log_file.read_text(encoding="utf-8").splitlines(keepends=True)
        except OSError as exc:
            raise PylogError(f"Unable to read log file: {exc}") from exc

        latest_index: int | None = None
        fence: str | None = None
        for index, line in enumerate(lines):
            content = line.rstrip("\r\n")
            fence_match = re.match(r"^ {0,3}(`{3,}|~{3,})", content)
            if fence is not None:
                if (
                    fence_match
                    and fence_match.group(1)[0] == fence[0]
                    and len(fence_match.group(1)) >= len(fence)
                ):
                    fence = None
                continue
            if fence_match:
                fence = fence_match.group(1)
                continue
            match = HEADING_RE.match(content)
            if match and len(match.group("marks")) == 2:
                latest_index = index

        if latest_index is None:
            return
        newline = lines[latest_index][len(lines[latest_index].rstrip("\r\n")) :]
        lines[latest_index] = subtitle + (newline or "\n")
        self._write_atomically(log_file, "".join(lines))

    @staticmethod
    def _write_atomically(path: Path, content: str) -> None:
        temporary_name: str | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=path.parent,
                prefix=f".{path.name}.",
                delete=False,
            ) as output:
                temporary_name = output.name
                output.write(content)
                output.flush()
                os.fsync(output.fileno())
            os.replace(temporary_name, path)
            temporary_name = None
        except OSError as exc:
            raise PylogError(f"Unable to write log file: {exc}") from exc
        finally:
            if temporary_name is not None:
                try:
                    Path(temporary_name).unlink()
                except OSError:
                    pass

    def _add_entry_metadata(self, text: str, entry_time: str) -> str:
        lines = text.splitlines()
        fence: str | None = None
        for index, line in enumerate(lines):
            fence_match = re.match(r"^ {0,3}(`{3,}|~{3,})", line)
            if fence is not None:
                if (
                    fence_match
                    and fence_match.group(1)[0] == fence[0]
                    and len(fence_match.group(1)) >= len(fence)
                ):
                    fence = None
                continue
            if fence_match:
                fence = fence_match.group(1)
                continue
            if HEADING_RE.match(line):
                while index + 1 < len(lines) and lines[index + 1] == "":
                    lines.pop(index + 1)
                lines[index + 1:index + 1] = ["", f"> {entry_time}", ""]
                return "\n".join(lines) + "\n"

        return f"> {entry_time}\n\n{text}\n"

    def append(self, log_file: Path, project: str, text: str, entry_time: str) -> None:
        processed = self.process(text).strip()
        if not processed:
            return
        try:
            existing = log_file.read_text(encoding="utf-8") if log_file.exists() else ""
            entry = self._add_entry_metadata(processed, entry_time)
            new_content = (
                existing.rstrip() + "\n\n" + entry
                if existing
                else f"# {project}\n\n{entry}"
            )
            log_file.parent.mkdir(parents=True, exist_ok=True)
            temporary_name: str | None = None
            try:
                with tempfile.NamedTemporaryFile(
                    mode="w",
                    encoding="utf-8",
                    dir=log_file.parent,
                    prefix=f".{log_file.name}.",
                    delete=False,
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


class Editor:
    """Runs the configured interactive editor."""

    def __init__(self, command_finder: Callable[[], list[str]]) -> None:
        self.command_finder = command_finder

    def run(self, temporary_file: Path) -> int:
        command = self.command_finder()
        if Path(command[0]).name == "nano":
            if markdown_syntax_available():
                command.extend(["--syntax=markdown"])
            else:
                print(
                    "Warning: Nano Markdown syntax definition was not found; "
                    "continuing without highlighting.",
                    file=sys.stderr,
                )
            try:
                content = temporary_file.read_text(encoding="utf-8")
            except OSError as exc:
                raise PylogError(f"Unable to read temporary file: {exc}") from exc
            line = content.count("\n") + 1
            column = len(content.rsplit("\n", 1)[-1]) + 1
            command.append(f"+{line},{column}")
        command.append(str(temporary_file))
        try:
            return subprocess.run(command).returncode
        except OSError as exc:
            raise PylogError(f"Unable to start editor: {exc}") from exc


class Viewer:
    """Runs batcat or bat with the required Markdown display options."""

    def __init__(self, finder: Callable[[], str | None] | None = None) -> None:
        self._finder = finder

    def find(self) -> str | None:
        if self._finder is not None:
            return self._finder()
        return shutil.which("batcat") or shutil.which("bat")

    def show(self, log_file: Path) -> int:
        executable = self.find()
        if executable is None:
            print("Error: batcat or bat is required to display logs.", file=sys.stderr)
            print("Please install bat.", file=sys.stderr)
            return 1
        try:
            return subprocess.run(
                [
                    executable,
                    "--language",
                    "markdown",
                    "--paging=never",
                    "--color=always",
                    "--style=numbers",
                    str(log_file),
                ]
            ).returncode
        except OSError as exc:
            raise PylogError(f"Unable to start viewer: {exc}") from exc


class Console:
    """Formats terminal output with optional ANSI color support."""

    RESET = "\033[0m"
    BOLD = "\033[1m"
    CYAN = "\033[36m"
    BLUE = "\033[34m"
    GREEN = "\033[32m"
    YELLOW = "\033[33m"
    DIM = "\033[2m"

    def __init__(self, stream: object | None = None, color: bool | None = None) -> None:
        self.stream = stream or sys.stdout
        if color is None:
            color = bool(getattr(self.stream, "isatty", lambda: False)())
            color = color and "NO_COLOR" not in os.environ
        self.color = color

    def style(self, text: str, *codes: str) -> str:
        if not self.color or not codes:
            return text
        return f"{''.join(codes)}{text}{self.RESET}"


class ConfigView:
    """Renders configuration as a compact, dependency-free terminal table."""

    def __init__(self, console: Console | None = None) -> None:
        self.console = console or Console()

    def render(self, rows: list[tuple[str, str]]) -> str:
        left_width = max(len("Setting"), *(len(label) for label, _ in rows))
        right_width = max(len("Value"), *(len(value) for _, value in rows))
        border = self.console.style(
            f"  ┌{'─' * (left_width + 2)}┬{'─' * (right_width + 2)}┐",
            self.console.DIM,
        )
        divider = self.console.style(
            f"  ├{'─' * (left_width + 2)}┼{'─' * (right_width + 2)}┤",
            self.console.DIM,
        )
        bottom = self.console.style(
            f"  └{'─' * (left_width + 2)}┴{'─' * (right_width + 2)}┘",
            self.console.DIM,
        )
        header = (
            self.console.style("Setting", self.console.BOLD, self.console.BLUE),
            self.console.style("Value", self.console.BOLD, self.console.CYAN),
        )
        lines = [
            self.console.style("pylog configuration", self.console.BOLD, self.console.CYAN),
            "",
            border,
            f"  │ {header[0]}{' ' * (left_width - len('Setting'))} │ "
            f"{header[1]}{' ' * (right_width - len('Value'))} │",
            divider,
        ]
        for index, (label, value) in enumerate(rows):
            label_text = self.console.style(label, self.console.BOLD, self.console.BLUE)
            value_text = self.console.style(value, self.console.GREEN)
            lines.append(
                f"  │ {label_text}{' ' * (left_width - len(label))} │ "
                f"{value_text}{' ' * (right_width - len(value))} │"
            )
            if index < len(rows) - 1:
                lines.append(divider)
        lines.extend([bottom, ""])
        return "\n".join(lines)


class PylogApplication:
    """Coordinates configuration, projects, Markdown, and external tools."""

    def __init__(
        self,
        paths: AppPaths | None = None,
        editor: Editor | None = None,
        viewer: Viewer | None = None,
        clock: Callable[[], str] | None = None,
        config_view: ConfigView | None = None,
    ) -> None:
        self.paths = paths or AppPaths.from_home()
        self.config = ConfigStore(self.paths)
        self.projects = ProjectStore(self.config)
        self.markdown = MarkdownService()
        self.editor = editor or Editor(find_editor)
        self.viewer = viewer or Viewer()
        self.clock = clock or (lambda: datetime.now().strftime("%Y-%m-%d - %H:%M:%S"))
        # Configuration rendering is only needed by ``pylog config``. Keep it
        # lazy so normal commands do not initialize terminal formatting.
        self.config_view = config_view

    def open_note(self) -> None:
        project_directory, project = self.projects.require_current()
        log_file = project_directory / LOG_FILENAME
        temporary_file = project_directory / TEMP_FILENAME
        try:
            if temporary_file.exists():
                print("Warning: recovering existing temporary content.", file=sys.stderr)
            else:
                temporary_file.write_text(
                    self.markdown.editor_template(log_file, project), encoding="utf-8"
                )
        except OSError as exc:
            raise PylogError(f"Unable to create temporary file: {exc}") from exc

        return_code = self.editor.run(temporary_file)
        if return_code != 0:
            raise PylogError(
                f"Editor exited unsuccessfully with status {return_code}; "
                "temporary content was preserved."
            )
        try:
            content = temporary_file.read_text(encoding="utf-8")
        except OSError as exc:
            raise PylogError(f"Unable to read temporary file: {exc}") from exc
        edited_subtitle = self.markdown.edited_subtitle(content, log_file, project)
        if edited_subtitle is not None:
            self.markdown.replace_latest_subtitle(log_file, edited_subtitle)
        content = self.markdown.extract_editor_content(content, log_file, project)
        if not content.strip():
            self._remove_temporary(temporary_file, "empty temporary file")
            return
        self.markdown.append(log_file, project, content, self.clock())
        self._remove_temporary(temporary_file, "temporary file")

    @staticmethod
    def _remove_temporary(path: Path, description: str) -> None:
        try:
            path.unlink()
        except OSError as exc:
            raise PylogError(f"Unable to remove {description}: {exc}") from exc

    def show_log(self) -> int:
        project_directory, _ = self.projects.require_current()
        return self.viewer.show(project_directory / LOG_FILENAME)

    def select_interactively(self) -> None:
        project = InteractiveProjectSelector(self.projects).choose()
        if project is None:
            self.show_projects()
            return
        self.projects.select(project)

    def show_projects(self) -> None:
        names = self.projects.names()
        current = self.projects.current_name()
        project_view = ProjectListView()
        print(project_view.render(names, current))

    def show_config(self) -> None:
        logs_directory = self.config.load_logs_directory()
        project = self.projects.current_name()
        project_directory = logs_directory / project if project else None
        viewer = self.viewer.find()
        configured_editor = os.environ.get("EDITOR")
        rows = [
            ("Application directory", str(self.paths.root)),
            ("Configuration file", str(self.paths.config)),
            ("Current project file", str(self.paths.current)),
            ("Logs directory", str(logs_directory)),
            ("Current project", project or "(none)"),
            ("Project directory", str(project_directory or "(none)")),
            (
                "Log file",
                str(project_directory / LOG_FILENAME if project_directory else "(none)"),
            ),
            (
                "Temporary file",
                str(project_directory / TEMP_FILENAME if project_directory else "(none)"),
            ),
            ("Editor", configured_editor or "nano (default)"),
            ("Viewer", viewer or "batcat or bat (not installed)"),
        ]
        config_view = self.config_view or ConfigView()
        print(config_view.render(rows))


# Compatibility adapters for the original public function-based API.
def app_directory() -> Path:
    return AppPaths.from_home().root


def config_path() -> Path:
    return AppPaths.from_home().config


def current_path() -> Path:
    return AppPaths.from_home().current


def default_logs_directory() -> Path:
    return AppPaths.from_home().default_logs


def load_config() -> Path:
    return ConfigStore(AppPaths.from_home()).load_logs_directory()


def validate_project_name(name: str) -> str:
    return ProjectName.validate(name)


def get_current_project() -> str | None:
    return ProjectStore(ConfigStore(AppPaths.from_home())).current_name()


def select_project(name: str) -> None:
    ProjectStore(ConfigStore(AppPaths.from_home())).select(name)


def list_projects() -> list[str]:
    return ProjectStore(ConfigStore(AppPaths.from_home())).names()


def adjust_headings(text: str) -> str:
    return MarkdownService().adjust_headings(text)


def process_markdown(text: str) -> str:
    return MarkdownService().process(text)


def timestamp() -> str:
    return datetime.now().strftime("%Y-%m-%d - %H:%M:%S")


def append_entry(
    log_file: Path, project: str, text: str, entry_timestamp: str | None = None
) -> None:
    MarkdownService().append(log_file, project, text, entry_timestamp or timestamp())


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
    return Editor(find_editor).run(temp_file)


def open_note() -> None:
    PylogApplication(editor=Editor(find_editor)).open_note()


def find_viewer() -> str | None:
    return Viewer().find()


def show_config() -> None:
    PylogApplication(viewer=Viewer(find_viewer)).show_config()


def show_log() -> int:
    return PylogApplication(viewer=Viewer(find_viewer)).show_log()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pylog", description="Record timestamped Markdown notes by project."
    )
    subparsers = parser.add_subparsers(dest="command")
    select_parser = subparsers.add_parser("select", help="select a project")
    select_parser.add_argument("project", nargs="?")
    subparsers.add_parser("cat", help="display the current project log")
    subparsers.add_parser("config", help="show active configuration and paths")
    subparsers.add_parser("list", help="list projects")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        application = PylogApplication(viewer=Viewer(find_viewer))
        if args.command is None:
            application.open_note()
        elif args.command == "select":
            if args.project is None:
                application.select_interactively()
            else:
                application.projects.select(args.project)
        elif args.command == "cat":
            return application.show_log()
        elif args.command == "config":
            application.show_config()
        elif args.command == "list":
            application.show_projects()
        else:
            raise PylogError("Invalid command usage.")
        return 0
    except PylogError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

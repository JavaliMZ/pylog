import os
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest import mock

import pylog


class PylogTestCase(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.TemporaryDirectory()
        self.addCleanup(self.home.cleanup)
        self.logs = Path(self.home.name) / "custom-logs"
        self.home_patch = mock.patch.object(Path, "home", return_value=Path(self.home.name))
        self.home_patch.start()
        self.addCleanup(self.home_patch.stop)
        self.editor_patch = mock.patch.dict(os.environ, {}, clear=False)
        self.editor_patch.start()
        os.environ.pop("EDITOR", None)
        self.addCleanup(self.editor_patch.stop)

    def test_config_creation_and_default_directory(self):
        self.assertEqual(pylog.load_config(), Path(self.home.name) / ".local/share/pylog/logs")
        self.assertTrue(pylog.config_path().is_file())
        self.assertEqual(pylog.config_path().read_text(), str(pylog.default_logs_directory().resolve()) + "\n")

    def test_config_loads_custom_absolute_directory(self):
        pylog.app_directory().mkdir(parents=True)
        pylog.config_path().write_text(str(self.logs) + "\n")
        self.assertEqual(pylog.load_config(), self.logs)

    def test_invalid_config_is_rejected(self):
        pylog.app_directory().mkdir(parents=True)
        pylog.config_path().write_text("relative/path\n")
        with self.assertRaises(pylog.PylogError):
            pylog.load_config()

    def test_select_creates_project_and_persists_selection(self):
        pylog.select_project("alpha")
        self.assertEqual(pylog.LOG_FILENAME, "pylog.md")
        self.assertEqual(pylog.TEMP_FILENAME, "pylog.md.tmp")
        self.assertTrue(pylog.load_config().joinpath("alpha", pylog.LOG_FILENAME).is_file())
        self.assertFalse(pylog.load_config().joinpath("alpha", "pylog.log").exists())
        self.assertEqual(pylog.get_current_project(), "alpha")

    def test_selection_persists_between_calls(self):
        pylog.select_project("alpha")
        self.assertEqual(pylog.get_current_project(), "alpha")

    def test_recent_projects_keep_five_most_recent_selections(self):
        for name in ("one", "two", "three", "four", "five", "six"):
            pylog.select_project(name)
        store = pylog.ProjectStore(pylog.ConfigStore(pylog.AppPaths.from_home()))
        self.assertEqual(store.recent_names(), ["six", "five", "four", "three", "two"])

    def test_interactive_selector_supports_down_and_enter(self):
        pylog.select_project("alpha")
        pylog.select_project("beta")
        store = pylog.ProjectStore(pylog.ConfigStore(pylog.AppPaths.from_home()))
        output = StringIO()
        selector = pylog.InteractiveProjectSelector(store, stdout=output)
        with mock.patch.object(selector, "_is_terminal", return_value=True), mock.patch.object(
            selector, "_read_key", side_effect=[selector.DOWN, selector.ENTER]
        ):
            self.assertEqual(selector.choose(), "alpha")

    def test_interactive_selector_decodes_arrow_escape_sequences(self):
        self.assertEqual(pylog.InteractiveProjectSelector._decode_escape(b"[A"), "up")
        self.assertEqual(pylog.InteractiveProjectSelector._decode_escape(b"[B"), "down")

    def test_escape_returns_to_the_full_project_list(self):
        pylog.select_project("beta")
        pylog.select_project("alpha")
        output = StringIO()
        with mock.patch.object(
            pylog.InteractiveProjectSelector, "choose", return_value=None
        ), redirect_stdout(output):
            pylog.PylogApplication().select_interactively()
        text = output.getvalue()
        self.assertIn("pylog projects (2)", text)
        self.assertIn("alpha", text)
        self.assertIn("beta", text)

    def test_list_command_prints_numbered_projects_and_current_marker(self):
        pylog.select_project("beta")
        pylog.select_project("alpha")
        output = StringIO()
        with redirect_stdout(output):
            self.assertEqual(pylog.main(["list"]), 0)
        text = output.getvalue()
        self.assertIn("pylog projects (2)", text)
        self.assertIn("alpha", text)
        self.assertIn("beta", text)
        self.assertIn("(current)", text)

    def test_select_command_accepts_optional_project_name(self):
        args = pylog.build_parser().parse_args(["select"])
        self.assertIsNone(args.project)

    def test_project_name_validation(self):
        for name in ("../escape", "a/b", r"a\b", ".", "..", ""):
            with self.assertRaises(pylog.PylogError):
                pylog.select_project(name)

    def test_list_projects_is_sorted_and_ignores_files(self):
        pylog.select_project("zeta")
        pylog.select_project("alpha")
        pylog.load_config().joinpath("ignored.txt").touch()
        self.assertEqual(pylog.list_projects(), ["alpha", "zeta"])

    def test_config_command_shows_active_paths_and_project(self):
        pylog.select_project("alpha")
        output = StringIO()
        with mock.patch("pylog.find_viewer", return_value="/usr/bin/bat"), redirect_stdout(output):
            self.assertEqual(pylog.main(["config"]), 0)
        text = output.getvalue()
        self.assertIn("pylog configuration", text)
        self.assertIn("│ Setting", text)
        self.assertIn("│ Configuration file", text)
        self.assertIn(str(pylog.config_path()), text)
        self.assertIn("│ Current project", text)
        self.assertIn("alpha", text)
        self.assertIn("│ Viewer", text)
        self.assertIn("/usr/bin/bat", text)

    def test_config_command_reports_no_selected_project(self):
        output = StringIO()
        with redirect_stdout(output):
            self.assertEqual(pylog.main(["config"]), 0)
        text = output.getvalue()
        self.assertIn("│ Current project", text)
        self.assertIn("(none)", text)
        self.assertIn("│ Project directory", text)

    def test_heading_adjustment_and_multiline_content(self):
        source = "# One\n\n## Two\ntext\n##### Five\n###### Six\n"
        expected = "## One\n\n### Two\ntext\n###### Five\n###### Six\n"
        self.assertEqual(pylog.adjust_headings(source), expected)

    def test_fenced_code_is_preserved(self):
        source = "```markdown\n# not a heading\n```\n# real\n"
        self.assertEqual(pylog.adjust_headings(source), "```markdown\n# not a heading\n```\n## real\n")

    def test_inline_code_is_preserved(self):
        source = "Use `# inline` here.\n# Real\n"
        self.assertEqual(pylog.adjust_headings(source), "Use `# inline` here.\n## Real\n")

    def test_timestamp_format(self):
        with mock.patch("pylog.datetime") as date:
            date.now.return_value.strftime.return_value = "2026-12-17 - 06:35:12"
            self.assertEqual(pylog.timestamp(), "2026-12-17 - 06:35:12")
            date.now.assert_called_once_with()

    def test_multiple_entries_do_not_overwrite(self):
        log_file = Path(self.home.name) / "log.md"
        pylog.append_entry(log_file, "alpha", "# First", "2026-12-17 - 01:02:03")
        pylog.append_entry(log_file, "alpha", "## Second", "2026-12-17 - 04:05:06")
        content = log_file.read_text()
        self.assertIn("# alpha", content)
        self.assertIn("> 2026-12-17 - 01:02:03", content)
        self.assertIn("> 2026-12-17 - 04:05:06", content)
        self.assertNotIn("## 2026-12-17", content)
        self.assertIn("## First", content)
        self.assertIn("### Second", content)
        self.assertEqual(content.count("# alpha"), 1)

    def test_timestamp_follows_user_title(self):
        log_file = Path(self.home.name) / "log.md"
        pylog.append_entry(log_file, "alpha", "# First\nDetails", "2026-12-17 - 01:02:03")
        self.assertEqual(
            log_file.read_text(),
            "# alpha\n\n## First\n\n> 2026-12-17 - 01:02:03\n\nDetails\n",
        )

    def test_missing_user_title_gets_default_entry_title(self):
        log_file = Path(self.home.name) / "log.md"
        pylog.append_entry(log_file, "alpha", "Details", "2026-12-17 - 01:02:03")
        self.assertEqual(
            log_file.read_text(),
            "# alpha\n\n> 2026-12-17 - 01:02:03\n\nDetails\n",
        )

    def test_editor_template_contains_project_and_latest_subtitle(self):
        log_file = Path(self.home.name) / "log.md"
        log_file.write_text("# alpha\n\n## Previous title\n\n### Previous subtitle\n")
        service = pylog.MarkdownService()
        self.assertEqual(
            service.editor_template(log_file, "alpha"),
            "# alpha\n\n## Previous title\n\n---------------------------------------\n\n",
        )

    def test_editor_template_defaults_without_previous_subtitle(self):
        log_file = Path(self.home.name) / "log.md"
        self.assertEqual(
            pylog.MarkdownService().editor_template(log_file, "alpha"),
            "# alpha\n\n---------------------------------------\n\n",
        )

    def test_unchanged_editor_references_are_not_logged(self):
        log_file = Path(self.home.name) / "log.md"
        service = pylog.MarkdownService()
        template = service.editor_template(log_file, "alpha")
        self.assertEqual(
            service.extract_editor_content(template + "Details", log_file, "alpha"),
            "Details",
        )

    def test_changed_editor_reference_is_logged(self):
        log_file = Path(self.home.name) / "log.md"
        service = pylog.MarkdownService()
        edited = "# alpha\n\n## Updated subtitle\n\n---------------------------------------\n\nDetails"
        self.assertEqual(
            service.extract_editor_content(edited, log_file, "alpha"),
            "Details",
        )

    def test_changed_editor_subtitle_becomes_entry_heading(self):
        log_file = Path(self.home.name) / "log.md"
        log_file.write_text("# alpha\n\n## Previous subtitle\n")
        service = pylog.MarkdownService()
        edited = "# alpha\n\n## Updated subtitle\n\n---------------------------------------\n\nDetails"
        service.replace_latest_subtitle(
            log_file, service.edited_subtitle(edited, log_file, "alpha")
        )
        content = service.extract_editor_content(edited, log_file, "alpha")
        service.append(log_file, "alpha", content, "2026-12-17 - 01:02:03")
        saved = log_file.read_text()
        self.assertIn("## Updated subtitle", saved)
        self.assertNotIn("### Updated subtitle", saved)
        self.assertIn("> 2026-12-17 - 01:02:03\n\nDetails", saved)

    def test_existing_temporary_file_is_recovered(self):
        pylog.select_project("alpha")
        temp_file = pylog.load_config() / "alpha" / pylog.TEMP_FILENAME
        temp_file.write_text("# recovered")
        with mock.patch("pylog.find_editor", return_value=["editor"]), mock.patch(
            "pylog.subprocess.run", return_value=mock.Mock(returncode=0)
        ):
            pylog.open_note()
        self.assertFalse(temp_file.exists())
        self.assertIn("## recovered", (pylog.load_config() / "alpha" / pylog.LOG_FILENAME).read_text())

    def test_empty_temporary_file_is_removed(self):
        pylog.select_project("alpha")
        temp_file = pylog.load_config() / "alpha" / pylog.TEMP_FILENAME
        with mock.patch("pylog.find_editor", return_value=["editor"]), mock.patch(
            "pylog.subprocess.run", side_effect=lambda command: (
                temp_file.write_text(""), mock.Mock(returncode=0)
            )[1]
        ):
            pylog.open_note()
        self.assertFalse(temp_file.exists())
        self.assertEqual((pylog.load_config() / "alpha" / pylog.LOG_FILENAME).read_text(), "")

    def test_editor_failure_preserves_temporary_file(self):
        pylog.select_project("alpha")
        temp_file = pylog.load_config() / "alpha" / pylog.TEMP_FILENAME
        with mock.patch("pylog.find_editor", return_value=["editor"]), mock.patch(
            "pylog.subprocess.run", return_value=mock.Mock(returncode=2)
        ):
            with self.assertRaises(pylog.PylogError):
                pylog.open_note()
        self.assertTrue(temp_file.exists())

    def test_nano_opens_at_end_of_temporary_file(self):
        temp_file = Path(self.home.name) / "pylog.md.tmp"
        temp_file.write_text("first line\nsecond line\n")
        with mock.patch("pylog.markdown_syntax_available", return_value=False), mock.patch(
            "pylog.subprocess.run", return_value=mock.Mock(returncode=0)
        ) as run:
            self.assertEqual(pylog.Editor(lambda: ["nano"]).run(temp_file), 0)
        run.assert_called_once_with(["nano", "+3,1", str(temp_file)])

    @mock.patch("pylog.shutil.which")
    def test_viewer_detection_prefers_batcat(self, which):
        which.side_effect = lambda name: "/usr/bin/batcat" if name == "batcat" else "/usr/bin/bat"
        self.assertEqual(pylog.find_viewer(), "/usr/bin/batcat")

    @mock.patch("pylog.shutil.which")
    def test_viewer_detection_falls_back_to_bat(self, which):
        which.side_effect = lambda name: None if name == "batcat" else "/usr/bin/bat"
        self.assertEqual(pylog.find_viewer(), "/usr/bin/bat")

    def test_viewer_execution_arguments(self):
        pylog.select_project("alpha")
        with mock.patch("pylog.find_viewer", return_value="/usr/bin/bat"), mock.patch(
            "pylog.subprocess.run", return_value=mock.Mock(returncode=0)
        ) as run:
            self.assertEqual(pylog.show_log(), 0)
        run.assert_called_once_with([
            "/usr/bin/bat", "--language", "markdown", "--paging=never", "--color=always",
            "--style=numbers",
            str(pylog.load_config() / "alpha" / pylog.LOG_FILENAME),
        ])


if __name__ == "__main__":
    unittest.main()

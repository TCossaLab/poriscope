"""
Tests for ``QtHandler``, the log handler that surfaces records as modal dialogs.

The dialog code had no tests at all before this file. That mattered: a plugin
name collision logs at ``ERROR`` during startup, and the parentless
``QMessageBox`` it raised arrived behind a main window that had not finished
painting - an invisible modal dialog holding the input grab, which is
indistinguishable from a hung application. Nothing asserted where the dialog
went, so nothing could have caught it.

``QMessageBox`` is patched in the handler's own namespace throughout, so these
run without putting a real modal dialog on screen and blocking the suite.
"""

import logging
from unittest.mock import MagicMock

import pytest

from poriscope.utils.QtHandler import MAX_PENDING_RECORDS, QtHandler
from poriscope.utils.ReplayGuard import (
    collect_errors,
    replaying,
    stop_collecting_errors,
)


def make_record(level: int, message: str = "something happened") -> logging.LogRecord:
    """
    Build a log record at a given level.

    :param level: The record's level.
    :type level: int
    :param message: The record's message.
    :type message: str
    :return: A record the handler can format and show.
    :rtype: logging.LogRecord
    """
    return logging.LogRecord(
        name="test",
        level=level,
        pathname=__file__,
        lineno=1,
        msg=message,
        args=(),
        exc_info=None,
    )


class _Collector:
    """Stands in for a replay: takes errors while it runs."""

    def __init__(self, running: bool = True) -> None:
        self.running = running
        self.taken: list = []

    def take_error(self, text: str) -> bool:
        if not self.running:
            return False
        self.taken.append(text)
        return True


@pytest.fixture
def handler() -> QtHandler:
    """
    A handler with a plain formatter, so the shown text is the message itself.

    :return: The handler under test.
    :rtype: QtHandler
    """
    h = QtHandler()
    h.setFormatter(logging.Formatter("%(message)s"))
    return h


class TestWhereTheDialogGoes:
    """The fix: a dialog belongs above the window the user is looking at."""

    def test_the_dialog_is_parented_to_the_active_window(self, handler, mocker):
        """
        A parentless QMessageBox can land behind the main window on Windows, and a
        modal dialog nobody can see reads as a freeze rather than an error.

        :param handler: The handler under test.
        :param mocker: Pytest-mock fixture.
        """
        box_cls = mocker.patch("poriscope.utils.QtHandler.QMessageBox")
        active = MagicMock(name="active window")
        mocker.patch(
            "poriscope.utils.QtHandler.QApplication.activeWindow", return_value=active
        )

        handler.show_message_box(make_record(logging.ERROR))

        assert box_cls.call_args[0][-1] is active

    def test_the_dialog_is_raised_and_activated(self, handler, mocker):
        """
        Belt and braces for startup, where ``activeWindow()`` is None because
        nothing has been shown yet and there is no parent to stack above.

        :param handler: The handler under test.
        :param mocker: Pytest-mock fixture.
        """
        box_cls = mocker.patch("poriscope.utils.QtHandler.QMessageBox")
        mocker.patch(
            "poriscope.utils.QtHandler.QApplication.activeWindow", return_value=None
        )

        handler.show_message_box(make_record(logging.ERROR))

        box = box_cls.return_value
        box.raise_.assert_called_once()
        box.activateWindow.assert_called_once()
        box.exec.assert_called_once()


class TestWhichDialog:
    """Severity picks the icon and the title, and the floor is WARNING."""

    def test_an_error_is_critical(self, handler, mocker):
        """
        :param handler: The handler under test.
        :param mocker: Pytest-mock fixture.
        """
        box_cls = mocker.patch("poriscope.utils.QtHandler.QMessageBox")
        mocker.patch(
            "poriscope.utils.QtHandler.QApplication.activeWindow", return_value=None
        )

        handler.show_message_box(make_record(logging.ERROR, "it broke"))

        icon, title, text = box_cls.call_args[0][:3]
        assert icon is box_cls.Icon.Critical
        assert title == "Error"
        assert text == "it broke"

    def test_a_warning_is_a_warning(self, handler, mocker):
        """
        Reachable only if the handler's level is lowered, which
        ``update_logging_level`` deliberately never does.

        :param handler: The handler under test.
        :param mocker: Pytest-mock fixture.
        """
        box_cls = mocker.patch("poriscope.utils.QtHandler.QMessageBox")
        mocker.patch(
            "poriscope.utils.QtHandler.QApplication.activeWindow", return_value=None
        )

        handler.show_message_box(make_record(logging.WARNING))

        icon, title, _ = box_cls.call_args[0][:3]
        assert icon is box_cls.Icon.Warning
        assert title == "Warning"

    def test_anything_below_warning_shows_nothing(self, handler, mocker):
        """Log severity is not a statement about how the user should be interrupted."""
        box_cls = mocker.patch("poriscope.utils.QtHandler.QMessageBox")
        mocker.patch(
            "poriscope.utils.QtHandler.QApplication.activeWindow", return_value=None
        )

        handler.show_message_box(make_record(logging.INFO))

        box_cls.assert_not_called()


class TestQueueingIsUnchanged:
    """The behaviour the fix had to leave alone."""

    def test_a_record_arriving_while_a_dialog_is_open_is_queued(self, handler, mocker):
        """
        A modal dialog runs its own event loop, during which more records arrive.
        They used to be dropped outright.

        :param handler: The handler under test.
        :param mocker: Pytest-mock fixture.
        """
        box_cls = mocker.patch("poriscope.utils.QtHandler.QMessageBox")
        mocker.patch(
            "poriscope.utils.QtHandler.QApplication.activeWindow", return_value=None
        )
        handler._dialog_open = True

        handler.show_message_box(make_record(logging.ERROR, "second problem"))

        box_cls.assert_not_called()
        assert len(handler._pending) == 1

    def test_a_repeat_of_what_is_on_screen_is_dropped(self, handler, mocker):
        """One dialog per distinct failure, not one per loop iteration."""
        mocker.patch("poriscope.utils.QtHandler.QMessageBox")
        handler._dialog_open = True
        handler._current_text = "the same thing"

        handler.show_message_box(make_record(logging.ERROR, "the same thing"))

        assert not handler._pending

    def test_a_burst_beyond_the_cap_is_collapsed(self, handler, mocker):
        """
        A failing per-event code path can log hundreds of records in a second, and
        one modal dialog each would wedge the application.

        :param handler: The handler under test.
        :param mocker: Pytest-mock fixture.
        """
        mocker.patch("poriscope.utils.QtHandler.QMessageBox")
        handler._dialog_open = True

        for i in range(MAX_PENDING_RECORDS + 5):
            handler.show_message_box(make_record(logging.ERROR, f"problem {i}"))

        assert len(handler._pending) == MAX_PENDING_RECORDS
        assert handler._suppressed == 5

    def test_the_dialog_flag_is_cleared_even_if_showing_raises(self, handler, mocker):
        """
        Without the ``finally``, one failed dialog would silently suppress every
        later one for the rest of the session.

        :param handler: The handler under test.
        :param mocker: Pytest-mock fixture.
        """
        mocker.patch(
            "poriscope.utils.QtHandler.QApplication.activeWindow", return_value=None
        )
        mocker.patch(
            "poriscope.utils.QtHandler.QMessageBox", side_effect=RuntimeError("no gui")
        )

        with pytest.raises(RuntimeError):
            handler.show_message_box(make_record(logging.ERROR))

        assert handler._dialog_open is False


class TestWhileReplaying:
    """A replayed step's errors do not open dialogs; the replay asks its own question."""

    def test_an_error_logged_while_replaying_opens_no_dialog(
        self, handler: QtHandler
    ) -> None:
        handler.emitter = MagicMock()

        with replaying():
            handler.emit(make_record(logging.ERROR))

        handler.emitter.emit_message.emit.assert_not_called()

    def test_an_error_logged_after_the_replay_still_does(
        self, handler: QtHandler
    ) -> None:
        handler.emitter = MagicMock()
        record = make_record(logging.ERROR)
        with replaying():
            pass

        handler.emit(record)

        handler.emitter.emit_message.emit.assert_called_once_with(record)

    def test_an_error_in_a_replayed_step_is_kept_for_the_replay_s_question(
        self, handler: QtHandler
    ) -> None:
        handler.emitter = MagicMock()
        collector = _Collector()
        collect_errors(collector)
        try:
            with replaying():
                handler.emit(make_record(logging.ERROR, "the column is gone"))
        finally:
            stop_collecting_errors(collector)

        handler.emitter.emit_message.emit.assert_not_called()
        assert collector.taken == ["the column is gone"]

    def test_an_error_in_a_replayed_step_goes_to_that_step_s_replay_alone(
        self, handler: QtHandler
    ) -> None:
        """With two tabs replaying, each question says what its own step reported."""
        handler.emitter = MagicMock()
        stepping, other = _Collector(), _Collector()
        collect_errors(stepping)
        collect_errors(other)
        try:
            with replaying(stepping):
                handler.emit(make_record(logging.ERROR, "the filter is gone"))
        finally:
            stop_collecting_errors(stepping)
            stop_collecting_errors(other)

        assert stepping.taken == ["the filter is gone"]
        assert other.taken == []

    def test_an_error_from_a_worker_goes_to_every_replay_running(
        self, handler: QtHandler, mocker
    ) -> None:
        """A worker's record carries no step, so no one replay can be told to own it."""
        mocker.patch.object(handler, "_show_dialog")
        one, another = _Collector(), _Collector()
        collect_errors(one)
        collect_errors(another)
        try:
            handler.show_message_box(make_record(logging.ERROR, "channel 5 is invalid"))
        finally:
            stop_collecting_errors(one)
            stop_collecting_errors(another)

        assert one.taken == ["channel 5 is invalid"]
        assert another.taken == ["channel 5 is invalid"]

    def test_an_error_from_a_worker_while_a_replay_runs_opens_no_dialog(
        self, handler: QtHandler, mocker
    ) -> None:
        """
        A finder's worker thread logs without the replaying flag; its record reaches the
        window's thread while the replay waits on the run.
        """
        shown = mocker.patch.object(handler, "_show_dialog")
        collector = _Collector()
        collect_errors(collector)
        try:
            handler.show_message_box(make_record(logging.ERROR, "channel 5 is invalid"))
        finally:
            stop_collecting_errors(collector)

        shown.assert_not_called()
        assert collector.taken == ["channel 5 is invalid"]

        handler.show_message_box(make_record(logging.ERROR, "after the replay"))
        shown.assert_called_once()

    def test_a_replay_that_stopped_running_but_was_never_unregistered_holds_nothing_back(
        self, handler: QtHandler, mocker
    ) -> None:
        """A replay left behind - its tab gone mid-run, say - must not hide every later error."""
        shown = mocker.patch.object(handler, "_show_dialog")
        collector = _Collector(running=False)
        collect_errors(collector)
        try:
            handler.show_message_box(make_record(logging.ERROR, "after the replay"))
        finally:
            stop_collecting_errors(collector)

        shown.assert_called_once()

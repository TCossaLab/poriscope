"""
A click the tab cannot act on is answered on the status panel.

A log line below ERROR reaches only the console and the log file, so a handler that logs a
warning and returns leaves the user looking at a button that did nothing. Each test here
drives one such click on a real tab, through ``handle_parameter_change`` as the controls
panel does, and reads what the tab put on the status panel.
"""

from pathlib import Path
from typing import Any, Dict, Iterator, List

import pytest
from PySide6.QtWidgets import QMessageBox

from poriscope.plugins.db_loaders.SQLiteDBLoader import SQLiteDBLoader
from tests.integration.flows._triad import (
    Triad,
    build_event_analysis_tab,
    build_rawdata_tab,
    build_triad,
)

READER = "reader"
FINDER = "finder"
LOADER = "events"
FITTER = "fitter"
WRITER = "writer"
DB_LOADER = "loader"


def listen(triad: Triad) -> List[str]:
    """Collect every line the tab's View and Controller put on the status panel."""
    said: List[str] = []
    triad.tab_view.add_text_to_display.connect(lambda text, source: said.append(text))
    triad.tab_controller.add_text_to_display.connect(
        lambda text, source: said.append(text)
    )
    return said


@pytest.fixture
def rawdata(
    qapp: Any, tmp_path: Path, sample_chimera: Dict[str, str]
) -> Iterator[Triad]:
    triad = build_rawdata_tab(tmp_path, sample_chimera, READER, FINDER)
    triad.said = listen(triad)  # type: ignore[attr-defined]
    yield triad
    triad.close()


def press(triad: Triad, action: str, **parameters: Any) -> List[str]:
    """Press a Raw Data control and return what the panel was told."""
    triad.tab_view.handle_parameter_change("rawdatacontrols", action, (parameters,))
    return triad.said  # type: ignore[attr-defined,no-any-return]


class TestRawData:
    @pytest.mark.timeout(120)
    def test_plot_events_with_two_channels_ticked_says_to_tick_one(
        self, rawdata: Triad
    ) -> None:
        channel = rawdata.channel  # type: ignore[attr-defined]

        said = press(
            rawdata,
            "plot_events",
            eventfinder=FINDER,
            filter="No Filter",
            channel=[str(channel), str(channel + 1)],
            event_index="0",
        )

        assert any("one channel at a time" in line for line in said), said

    @pytest.mark.timeout(120)
    def test_the_left_trace_arrow_at_the_start_says_it_cannot_go_further(
        self, rawdata: Triad
    ) -> None:
        channel = rawdata.channel  # type: ignore[attr-defined]

        said = press(
            rawdata,
            "shift_trace_backward",
            reader=READER,
            filter="No Filter",
            channel=[str(channel)],
            start_time=0.0,
            length=0.05,
        )

        assert any("left past 0 s" in line for line in said), said

    @pytest.mark.timeout(120)
    def test_the_timer_with_no_event_finder_says_to_add_one(
        self, rawdata: Triad
    ) -> None:
        said = press(rawdata, "timer", eventfinder="No Eventfinder")

        assert any("event finder first" in line for line in said), said

    @pytest.mark.timeout(120)
    def test_commit_events_with_no_channel_ticked_says_nothing_was_committed(
        self, rawdata: Triad
    ) -> None:
        said = press(rawdata, "commit_events", writer="a writer", channel=[])

        assert any("No channel is ticked" in line for line in said), said
        assert not any("settings of a writer" in line for line in said), said

    @pytest.mark.timeout(120)
    def test_a_baseline_fit_that_fails_says_which_channel_and_why(
        self, rawdata: Triad, mocker: Any
    ) -> None:
        channel = rawdata.channel  # type: ignore[attr-defined]
        mocker.patch.object(
            rawdata.tab_controller.model,
            "get_baseline_stats",
            side_effect=ValueError("the chunk has no spread"),
        )

        said = press(
            rawdata,
            "get_baseline_stats",
            reader=READER,
            filter="No Filter",
            channel=[str(channel)],
            start_time=0.2,
            length=0.05,
        )

        assert any(
            f"channel {channel}" in line and "the chunk has no spread" in line
            for line in said
        ), said


@pytest.fixture
def fitting(qapp: Any, tmp_path: Path, sample_events_db: str) -> Iterator[Triad]:
    triad = build_event_analysis_tab(tmp_path, sample_events_db, LOADER, FITTER, WRITER)
    triad.said = listen(triad)  # type: ignore[attr-defined]
    yield triad
    triad.close()


class TestEventAnalysis:
    @pytest.mark.timeout(120)
    def test_commit_events_with_no_channel_ticked_says_nothing_was_written(
        self, fitting: Triad
    ) -> None:
        fitting.tab_controller.write_events(WRITER, [])

        said = fitting.said  # type: ignore[attr-defined]
        assert any("No channel is ticked" in line for line in said), said

    @pytest.mark.timeout(120)
    def test_events_the_fitter_holds_no_fit_for_are_named(
        self, fitting: Triad, mocker: Any
    ) -> None:
        """A fitted channel can hold events with no fit; drawing them bare needs a word."""
        controller = fitting.tab_controller
        mocker.patch.object(controller, "_fitting_is_done", return_value=True)
        mocker.patch.object(controller, "_load_one_fit", return_value=None)
        mocker.patch.object(controller, "_load_one_feature_set", return_value=None)

        drawn = controller.load_event_plot(LOADER, FITTER, 0, "0-1", "", False)

        said = fitting.said  # type: ignore[attr-defined]
        assert drawn is True
        assert any(
            FITTER in line and "no fit for events 0, 1" in line for line in said
        ), said


class TestAFilterThatCannotBeLoaded:
    @pytest.mark.timeout(120)
    def test_a_live_trace_says_it_went_ahead_without_the_filter(
        self, rawdata: Triad
    ) -> None:
        """Outside a replay the work still goes ahead unfiltered, and says so."""
        channel = rawdata.channel  # type: ignore[attr-defined]

        drawn = rawdata.tab_controller.load_trace_data(
            READER, [channel], 0.2, 0.05, "a filter that is not there", False
        )

        said = rawdata.said  # type: ignore[attr-defined]
        assert drawn is True
        assert any(
            "a filter that is not there" in line and "without a filter" in line
            for line in said
        ), said


def subset_tab(subclass: str, tmp_path: Path, database: str) -> Triad:
    """A Metadata or Protein tab with a real loader over the synthetic database."""
    triad = build_triad(subclass, tmp_path)
    loader = SQLiteDBLoader()
    settings = loader.get_empty_settings(standalone=True)
    settings["Input File"]["Value"] = database
    loader.apply_settings(settings)
    triad.register(loader, "MetaDatabaseLoader", DB_LOADER)
    triad.said = listen(triad)  # type: ignore[attr-defined]
    return triad


@pytest.fixture
def metadata(qapp: Any, tmp_path: Path, sample_metadata_db: str) -> Iterator[Triad]:
    triad = subset_tab("MetadataController", tmp_path, sample_metadata_db)
    yield triad
    triad.close()


@pytest.fixture
def protein(qapp: Any, tmp_path: Path, sample_metadata_db: str) -> Iterator[Triad]:
    triad = subset_tab("ProteinController", tmp_path, sample_metadata_db)
    yield triad
    triad.close()


class _Ticked:
    """Stands in for the filter box: answers with the filters ticked in it."""

    def __init__(self, *names: str) -> None:
        self._names = list(names)

    def getSelectedItems(self) -> List[str]:
        return list(self._names)


class TestMetadataAndProtein:
    @pytest.mark.timeout(120)
    def test_update_plot_again_with_nothing_changed_says_it_is_already_drawn(
        self, metadata: Triad
    ) -> None:
        plot = dict(
            loader=DB_LOADER,
            plot_type="Histogram",
            axes=["max_deviation", "start_time", "max_blockage"],
            logs=[False, False, False],
            bins=[20],
            sizes=False,
            filters={"everything": "duration >= 0"},
            scope={"exp_a": ["0"]},
        )
        assert metadata.tab_controller.overlay_plot(**plot) is True

        again = metadata.tab_controller.overlay_plot(**plot)

        said = metadata.said  # type: ignore[attr-defined]
        assert again is False
        assert any("already on the plot" in line for line in said), said

    @pytest.mark.timeout(120)
    def test_the_filter_pencil_with_two_filters_ticked_says_to_tick_one(
        self, metadata: Triad
    ) -> None:
        metadata.tab_view._show_filter_info_dialog(
            _Ticked("one", "another"), {"db_loader": DB_LOADER}
        )

        said = metadata.said  # type: ignore[attr-defined]
        assert any("exactly one filter" in line for line in said), said

    @pytest.mark.timeout(120)
    def test_a_decimal_comma_in_the_pore_diameter_is_answered(
        self, protein: Triad
    ) -> None:
        protein.tab_view.handle_parameter_change(
            "proteincontrols",
            "update_plot",
            (
                {
                    "db_loader": DB_LOADER,
                    "bins": None,
                    "sizes": False,
                    "pore_diameter": "1,5",
                    "pore_length": "30",
                    "n_values": "100",
                },
            ),
        )

        said = protein.said  # type: ignore[attr-defined]
        assert any("must be numbers" in line for line in said), said


class TestTheSharedPanel:
    """The status panel is shared: a tab's repeat is left out only directly under itself."""

    @staticmethod
    def shown(triad: Triad, line: str) -> int:
        return int(triad.view.text_display_widget.toPlainText().count(line))

    @pytest.mark.timeout(120)
    def test_a_refusal_is_shown_again_once_the_shell_has_written_below_it(
        self, metadata: Triad
    ) -> None:
        controller = metadata.tab_controller
        controller._say_once("Pick one filter")
        metadata.view.add_text_to_display("A plugin was loaded", "MainController")

        controller._say_once("Pick one filter")

        assert self.shown(metadata, "Pick one filter") == 2

    @pytest.mark.timeout(120)
    def test_a_refusal_directly_under_itself_is_still_left_out(
        self, metadata: Triad
    ) -> None:
        controller = metadata.tab_controller
        controller._say_once("Pick one filter")

        controller._say_once("Pick one filter")

        assert self.shown(metadata, "Pick one filter") == 1


class TestTheShell:
    @pytest.mark.timeout(120)
    def test_asking_for_a_tab_that_is_already_open_shows_it(
        self, metadata: Triad
    ) -> None:
        """The Analysis menu on an open tab goes to it, as its sidebar button does."""
        window = metadata.view
        metadata.controller.instantiate_analysis_tab("RawDataController")
        assert window.page_title_label.text() == "RawDataView"

        window.on_load_analysis_tab_button_click("MetadataController")

        assert window.page_title_label.text() == "MetadataView"

    @pytest.mark.timeout(120)
    def test_abort_analysis_with_no_tab_open_says_there_is_nothing_to_abort(
        self, metadata: Triad, mocker: Any
    ) -> None:
        shell = metadata.controller
        mocker.patch.object(shell, "analysis_tabs", {})

        shell.handle_abort_all_analysis()

        panel = metadata.view.text_display_widget.toPlainText()
        assert "Nothing to abort" in panel

    @pytest.mark.timeout(120)
    def test_reset_settings_does_not_promise_a_restart_it_does_not_need(
        self, metadata: Triad, mocker: Any
    ) -> None:
        """Resetting re-scans the default plugin folder at once; the prompt must not say later."""
        asked = mocker.patch(
            "poriscope.views.settings_window.QMessageBox.question",
            return_value=QMessageBox.Cancel,
        )

        metadata.view.settings_window.handle_reset_app_config()

        text = asked.call_args.args[2]
        assert "next start" not in text
        assert "at once" in text

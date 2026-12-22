"""
A replayed step whose recorded filter cannot be loaded is not replayed without it.

A session names each step's filter by its key. When that filter did not restore - its plugin
is not installed on this machine, say, or its saved settings are refused - a live click may
still go ahead unfiltered, but a replay has to reproduce what was recorded: an unfiltered
trace, Find or Fit is a different result. So the step fails, the status panel names the
filter, and the replay asks its question. These tests build a real Raw Data tab with a
reader and a finder and no filter, and replay entries that name one.
"""

from pathlib import Path
from typing import Any, Dict, Iterator, List

import pytest

from tests.integration.flows._triad import Triad, build_rawdata_tab, named

READER = "reader"
FINDER = "finder"
GONE = "a filter that did not restore"


def _entry(triad: Triad, action: str, *values: Any) -> Dict[str, Any]:
    return {"action": action, "args": [], "kwargs": named(triad, action, *values)}


@pytest.fixture
def rawdata(
    qapp: Any, tmp_path: Path, sample_chimera: Dict[str, str]
) -> Iterator[Triad]:
    triad = build_rawdata_tab(tmp_path, sample_chimera, READER, FINDER)
    said: List[str] = []
    triad.tab_controller.add_text_to_display.connect(
        lambda text, source: said.append(text)
    )
    triad.said = said  # type: ignore[attr-defined]
    yield triad
    triad.close()


def _replay(triad: Triad, qtbot: Any, mocker: Any, entry: Dict[str, Any]) -> Any:
    """Replay one entry through the tab's sequence; return the stand-in for its question."""
    ask = mocker.patch.object(
        triad.tab_view, "ask_after_replay_failure", return_value="keep"
    )
    controller = triad.tab_controller
    assert controller.start_replay([entry])
    qtbot.waitUntil(lambda: not controller.is_replaying(), timeout=30000)
    return ask


@pytest.mark.timeout(120)
def test_a_replayed_trace_is_not_drawn_without_its_recorded_filter(
    rawdata: Triad, qtbot: Any, mocker: Any
) -> None:
    channel = rawdata.channel  # type: ignore[attr-defined]
    drawn = mocker.spy(rawdata.tab_view, "set_trace_data")

    ask = _replay(
        rawdata,
        qtbot,
        mocker,
        _entry(rawdata, "update_trace", READER, [channel], 0.2, 0.05, GONE, False),
    )

    said = rawdata.said  # type: ignore[attr-defined]
    assert all(
        len(call.args[0]) == 0 for call in drawn.call_args_list
    ), "drawn unfiltered"
    assert any(GONE in line for line in said), said
    ask.assert_called_once()
    assert ask.call_args.args[3] == "update_trace"


@pytest.mark.timeout(120)
def test_a_replayed_find_is_not_launched_without_its_recorded_filter(
    rawdata: Triad, qtbot: Any, mocker: Any
) -> None:
    channel = rawdata.channel  # type: ignore[attr-defined]
    controller = rawdata.tab_controller
    launched = mocker.spy(controller.model, "run_generators")

    ask = _replay(
        rawdata,
        qtbot,
        mocker,
        _entry(rawdata, "find_events", FINDER, channel, [(0.0, 0.5)], GONE, {}),
    )

    said = rawdata.said  # type: ignore[attr-defined]
    assert launched.call_count == 0, "the Find ran unfiltered"
    assert any(GONE in line for line in said), said
    ask.assert_called_once()
    assert ask.call_args.args[3] == "find_events"


@pytest.mark.timeout(120)
def test_a_live_trace_still_goes_ahead_when_its_filter_cannot_be_loaded(
    rawdata: Triad,
) -> None:
    """Outside a replay the work is still worth doing unfiltered, as it always was."""
    channel = rawdata.channel  # type: ignore[attr-defined]

    drawn = rawdata.tab_controller.load_trace_data(
        READER, [channel], 0.2, 0.05, GONE, False
    )

    assert drawn is True

"""
The two peak finders turn a sublevel's start time back into the sample it names.

``PeakFinder`` and ``Basic_PeakFinder`` store each sublevel's start as a time in
microseconds (``index * dt_us``) and, to measure the event's blockage level, turn the first
and last of those back into sample indices. A time multiplied back by the sample rate
lands a hair under its index for about four indices in ten at 5 MHz and at 833 kHz, so
truncating it with ``int`` read the level from a slice that began or ended one sample
early. The slice has to be exactly the samples between the two sublevel starts.
"""

from pathlib import Path
from typing import Any, List, Tuple, Type

import numpy as np
import pytest

from poriscope.plugins.eventfitters.Basic_PeakFinder import Basic_PeakFinder
from poriscope.plugins.eventfitters.PeakFinder import PeakFinder
from poriscope.utils.MetaEventFitter import MetaEventFitter
from tests.synthetic_data.synthetic_events_db import generate_events_database
from tests.unit.plugins.conformance._recipes import (
    BASELINE_PA,
    EVENT_AMPLITUDE_PA,
    EVENTS_CHANNEL,
    EVENTS_COUNT,
    NOISE_STD_PA,
    PEAKED_EVENTS_DIP_PA,
    PEAKED_EVENTS_DIP_WIDTH_SAMPLES,
    PEAKFINDER_DIP_PA,
    PEAKFINDER_DIP_WIDTH_SAMPLES,
    build_event_fitter,
    build_event_loader,
)

# A rate at which ``index * dt_us * samplerate * 1e-6`` falls short of ``index`` often.
SAMPLERATE_HZ = 5_000_000.0


@pytest.mark.parametrize(
    "fitter_cls, dip_pa, dip_width",
    [
        pytest.param(
            PeakFinder,
            PEAKFINDER_DIP_PA,
            PEAKFINDER_DIP_WIDTH_SAMPLES,
            id="PeakFinder",
        ),
        pytest.param(
            Basic_PeakFinder,
            PEAKED_EVENTS_DIP_PA,
            PEAKED_EVENTS_DIP_WIDTH_SAMPLES,
            id="Basic_PeakFinder",
        ),
    ],
)
def test_the_level_is_read_from_the_samples_between_the_first_and_last_sublevel(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fitter_cls: Type[MetaEventFitter],
    dip_pa: float,
    dip_width: int,
) -> None:
    database = generate_events_database(
        tmp_path / "events.sqlite3",
        channel_id=EVENTS_CHANNEL,
        num_events=EVENTS_COUNT,
        samplerate=SAMPLERATE_HZ,
        baseline_mean_pA=BASELINE_PA,
        baseline_std_pA=NOISE_STD_PA,
        event_amplitude_pA=EVENT_AMPLITUDE_PA,
        sublevel_dip_pA=dip_pa,
        sublevel_dip_width_samples=dip_width,
        # Varied, so the last sublevel starts on many different indices.
        event_length_range_samples=(240, 300),
    )
    populate = fitter_cls._populate_event_metadata
    find_level = fitter_cls.find_mode_blockage_level  # type: ignore[attr-defined]
    handed_over: List[np.ndarray] = []
    events: List[Tuple[np.ndarray, List[np.ndarray]]] = []
    fell_short = 0

    def record_level(self: Any, data: Any, *args: Any, **kwargs: Any) -> Any:
        handed_over.append(np.array(data, copy=True))
        return find_level(self, data, *args, **kwargs)

    def record_event(
        self: Any,
        data: Any,
        samplerate: float,
        baseline_mean: Any,
        baseline_std: Any,
        sublevel_metadata: Any,
    ) -> Any:
        nonlocal fell_short
        handed_over.clear()
        result = populate(
            self, data, samplerate, baseline_mean, baseline_std, sublevel_metadata
        )
        starts = np.asarray(sublevel_metadata["sublevel_start_times"], dtype=float)
        first, last = (float(t) * samplerate * 1e-6 for t in (starts[1], starts[-1]))
        # Each is a whole sample index but for the last bits of the float.
        assert abs(first - round(first)) < 1e-6 and abs(last - round(last)) < 1e-6
        fell_short += int(first) != round(first) or int(last) != round(last)
        events.append((np.asarray(data)[round(first) : round(last)], list(handed_over)))
        return result

    monkeypatch.setattr(fitter_cls, "find_mode_blockage_level", record_level)
    monkeypatch.setattr(fitter_cls, "_populate_event_metadata", record_event)

    loader = build_event_loader(str(database.db_path))
    try:
        fitter = build_event_fitter(fitter_cls, loader)
        for _progress in fitter.fit_events(EVENTS_CHANNEL):
            pass
    finally:
        loader.close_resources()

    assert events, "no event reached its event metadata"
    assert fell_short, "no start time fell short of its index, so this checks nothing"
    wrong = [
        number
        for number, (between_the_starts, slices) in enumerate(events)
        if not any(np.array_equal(between_the_starts, s) for s in slices)
    ]
    assert not wrong, (
        f"{len(wrong)} of {len(events)} events had their level read from other "
        f"samples than those between the first and last sublevel start: {wrong[:10]}"
    )

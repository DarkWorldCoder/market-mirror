from unittest.mock import patch

import pytest

from app.services import simulation_config_generator as config


@pytest.fixture
def generator():
    with patch.object(config, "OpenAI"):
        return config.SimulationConfigGenerator(api_key="test")


def test_generated_hours_keep_valid_integers_and_warn_once(generator):
    raw = {"peak_hours": [23, "19", 24, -1, True, 2.5, 0], "work_hours": [False, 7],
           "morning_hours": [], "off_peak_hours": "12"}
    with patch.object(config.logger, "warning") as warning:
        parsed = generator._parse_time_config(raw, 50)
    assert parsed.peak_hours == [23, 0]
    assert parsed.work_hours == [7]
    assert parsed.morning_hours == [6, 7, 8]
    assert parsed.off_peak_hours == [0, 1, 2, 3, 4, 5]
    assert raw["peak_hours"] == [23, "19", 24, -1, True, 2.5, 0]
    warning.assert_called_once()


@pytest.mark.parametrize("invalid", [None, 0, -1, "60", True, 2.5])
def test_invalid_durations_and_missing_hours_use_defaults(generator, invalid):
    raw = {"total_simulation_hours": invalid, "minutes_per_round": invalid, "work_hours": [24, -1]}
    with patch.object(config.logger, "warning") as warning:
        parsed = generator._parse_time_config(raw, 50)
    assert (parsed.total_simulation_hours, parsed.minutes_per_round) == (72, 60)
    assert parsed.work_hours == list(range(9, 19))
    warning.assert_called_once()


def test_valid_and_omitted_settings_do_not_warn(generator):
    raw = {"peak_hours": [23, 0, 1], "minutes_per_round": 30, "total_simulation_hours": 48}
    with patch.object(config.logger, "warning") as warning:
        parsed = generator._parse_time_config(raw, 50)
    assert parsed.peak_hours == [23, 0, 1]
    assert (parsed.minutes_per_round, parsed.total_simulation_hours) == (30, 48)
    assert (parsed.agents_per_hour_min, parsed.agents_per_hour_max) == (3, 10)
    warning.assert_not_called()

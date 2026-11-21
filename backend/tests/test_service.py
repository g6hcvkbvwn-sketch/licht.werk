import pytest

from lichtwerk.output import GatedDmxOutput, SimulatedDmxOutput
from lichtwerk.service import LightingService


def test_channel_command_updates_simulated_universe() -> None:
    output = SimulatedDmxOutput()
    service = LightingService(output, (6,))

    service.set_channel(universe=6, channel=1, value=255)

    slots = output.read_universe(6)
    assert slots[0] == 255
    assert slots[1:3] == (0, 0)
    assert len(slots) == 512


def test_blackout_zeros_output_without_destroying_desired_values() -> None:
    output = SimulatedDmxOutput()
    service = LightingService(output, (6,))
    service.set_channel(universe=6, channel=2, value=127)

    service.set_blackout(True)
    assert set(output.read_universe(6)) == {0}
    assert service.blackout_active()

    service.set_blackout(False)
    assert output.read_universe(6)[1] == 127
    assert not service.blackout_active()


def test_channel_updates_during_blackout_remain_hidden_until_release() -> None:
    output = SimulatedDmxOutput()
    service = LightingService(output, (6,))
    service.set_blackout(True)

    service.set_channel(universe=6, channel=3, value=64)

    assert set(output.read_universe(6)) == {0}
    service.set_blackout(False)
    assert output.read_universe(6)[2] == 64


def test_rejects_unconfigured_universe() -> None:
    service = LightingService(SimulatedDmxOutput(), (6,))

    with pytest.raises(ValueError, match="not configured"):
        service.set_channel(universe=5, channel=1, value=1)


def test_refresh_resends_current_effective_values_only_when_due(clock) -> None:
    class Recorder:
        def __init__(self) -> None:
            self.sent = []

        def send_universe(self, universe, slots) -> None:
            self.sent.append((universe, tuple(slots)))

    real = Recorder()
    gate = GatedDmxOutput(real, [6])
    service = LightingService(gate, (5, 6), clock=clock)
    gate.arm()
    service.set_channels(6, {1: 100, 2: 40})
    service.set_blackout_keep({6: frozenset({2})})
    service.set_blackout(True)
    real.sent.clear()

    clock.now += 0.99
    service.refresh_if_due()
    assert real.sent == []
    clock.now += 0.01
    service.refresh_if_due()
    assert len(real.sent) == 1
    assert real.sent[0][0] == 6
    assert real.sent[0][1][:2] == (0, 40)

    service.set_blackout(False)
    service.set_channel(6, 1, 150)
    real.sent.clear()
    clock.now += 1
    service.refresh_if_due()
    assert real.sent[0][1][:2] == (150, 40)
    gate.disarm()
    real.sent.clear()
    clock.now += 1
    service.refresh_if_due()
    assert real.sent == []

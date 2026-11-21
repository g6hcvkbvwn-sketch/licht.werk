import subprocess

import pytest
from fastapi.testclient import TestClient

from lichtwerk.api import create_app
from lichtwerk.config import AppConfig, DEFAULT_FIXTURES_DIR
from lichtwerk.fixtures import load_fixture_library
from lichtwerk.network_settings import NetworkSettings, NetworkStore, apply_network, load_network
from lichtwerk.ola_runtime import prepare_owned_ola, verify_ola_network
from lichtwerk.output import OutputError
from lichtwerk.patch import PatchedFixture, build_patch


def fixture(fixture_id, universe, address):
    return PatchedFixture(
        id=fixture_id, name=fixture_id, definition="cameo-thunder-wash-100-rgb",
        mode="6Ch", universe=universe, start_address=address,
    )


def test_settings_are_saved_without_changing_running_output(tmp_path):
    library = load_fixture_library(DEFAULT_FIXTURES_DIR)
    patch = build_patch([fixture("bar", 5, 1)], library, [5, 6])
    config = AppConfig(universes=[5, 6])
    store = NetworkStore(tmp_path / "network.json", config, patch, library, None)
    app = create_app(config, patch=patch, fixture_library=library, network_store=store)
    with TestClient(app) as client:
        response = client.put("/api/network", json={"interface_ip": "2.0.0.1", "universe": 6})
        assert response.status_code == 200
        assert response.json()["restart_required"]
        assert response.json()["fixture_universes"] == [5]
        assert client.get("/api/fixtures").json()[0]["universe"] == 5
    network = load_network(store.path)
    assert network is not None
    moved_config, moved_patch = apply_network(network, config, patch, library)
    assert moved_config.output_mode == "simulated"
    assert moved_patch.get("bar").patch.universe == 6
    assert patch.get("bar").patch.universe == 5
    assert moved_patch.get("bar").patch.start_address == 1


def test_invalid_or_colliding_change_is_not_saved(tmp_path):
    library = load_fixture_library(DEFAULT_FIXTURES_DIR)
    patch = build_patch([fixture("bar-a", 5, 1), fixture("bar-b", 6, 1)], library, [5, 6])
    config = AppConfig(universes=[5, 6])
    store = NetworkStore(tmp_path / "network.json", config, patch, library, None)
    with TestClient(create_app(config, patch=patch, fixture_library=library, network_store=store)) as client:
        collision = client.put("/api/network", json={"interface_ip": "2.0.0.1", "universe": 6})
        assert collision.status_code == 422
        invalid = client.put("/api/network", json={"interface_ip": "127.0.0.1", "universe": 6})
        assert invalid.status_code == 422
    assert not store.path.exists()


def test_ola_configuration_preserves_other_mappings(tmp_path):
    artnet = tmp_path / "ola-artnet.conf"
    ports = tmp_path / "ola-port.conf"
    artnet.write_text("ip = 2.0.0.1\nnet = 0\nsubnet = 0\noutput_ports = 4\n", encoding="utf-8")
    ports.write_text("2-1-O-0 = 5\n2-1-O-2 = 4\n", encoding="utf-8")
    prepare_owned_ola(tmp_path, NetworkSettings(interface_ip="2.0.0.2", universe=6))
    assert artnet.read_text() == "ip = 2.0.0.2\nnet = 0\nsubnet = 0\noutput_ports = 4\n"
    assert ports.read_text() == "2-1-O-0 = 5\n2-1-O-2 = 4\n2-1-O-1 = 6\n"
    assert (tmp_path / "ola-port.conf.bak").read_text() == "2-1-O-0 = 5\n2-1-O-2 = 4\n"


def test_ola_configuration_refuses_to_replace_other_ports(tmp_path):
    artnet = tmp_path / "ola-artnet.conf"
    ports = tmp_path / "ola-port.conf"
    artnet.write_text("ip = 2.0.0.1\nnet = 0\nsubnet = 0\noutput_ports = 4\n", encoding="utf-8")
    original = "".join(f"2-1-O-{i} = {i}\n" for i in range(4))
    ports.write_text(original, encoding="utf-8")
    with pytest.raises(ValueError, match="No free"):
        prepare_owned_ola(tmp_path, NetworkSettings(interface_ip="2.0.0.2", universe=6))
    assert artnet.read_text().startswith("ip = 2.0.0.1")
    assert ports.read_text() == original


def test_ola_check_requires_interface_and_mapping_on_same_device(tmp_path, monkeypatch):
    olad = tmp_path / "olad"
    utility = tmp_path / "ola_dev_info"
    utility.touch()
    monkeypatch.setattr("lichtwerk.ola_runtime.find_olad", lambda: str(olad))
    settings = NetworkSettings(interface_ip="2.0.0.1", universe=6)
    output = (
        "Device 1: ArtNet [2.0.0.1]\n  port 0, OUT ArtNet Universe 0:0:5, patched to universe 5\n"
        "Device 2: ArtNet [2.0.0.2]\n  port 0, OUT ArtNet Universe 0:0:6, patched to universe 6\n"
    )
    monkeypatch.setattr(
        subprocess, "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(args[0], 0, output, ""),
    )
    with pytest.raises(OutputError, match="not configured"):
        verify_ola_network(settings)
    output = "Device 1: ArtNet [2.0.0.1]\n  port 1, OUT ArtNet Universe 0:0:6, patched to universe 6\n"
    verify_ola_network(settings)


def test_network_override_preserves_safety_gate_and_other_configuration():
    library = load_fixture_library(DEFAULT_FIXTURES_DIR)
    patch = build_patch([fixture("bar", 5, 1)], library, [5, 6])
    config = AppConfig.validate_configuration({
        "output_mode": "ola", "physical_output_enabled": False,
        "universes": [5, 6], "ola": {"allowed_universes": [5]},
    })
    updated, moved = apply_network(NetworkSettings(interface_ip="2.0.0.1", universe=6), config, patch, library)
    assert updated.ola is not None and updated.ola.allowed_universes == [6]
    assert not updated.physical_output_enabled
    assert config.ola is not None and config.ola.allowed_universes == [5]
    assert moved.get("bar").patch.universe == 6

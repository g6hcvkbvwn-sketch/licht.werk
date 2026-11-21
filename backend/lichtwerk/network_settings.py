"""Restart-based settings for the Art-Net interface and the lighting universe."""

import ipaddress
from pathlib import Path
from threading import RLock
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field, StrictInt, ValidationError, field_validator

from .config import AppConfig
from .fixtures import FixtureDefinition
from .patch import Patch, build_patch
from .scenes import write_json_atomic


class NetworkSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    interface_ip: str
    universe: StrictInt = Field(ge=0, le=7)

    @field_validator("interface_ip")
    @classmethod
    def valid_interface(cls, value: str) -> str:
        try:
            address = ipaddress.IPv4Address(value)
        except ipaddress.AddressValueError as error:
            raise ValueError("Enter a valid IPv4 address for the Mac's Art-Net interface.") from error
        if address.is_unspecified or address.is_loopback or address.is_multicast or address.is_reserved:
            raise ValueError("Choose a unicast IPv4 address on the Mac's Art-Net interface.")
        return str(address)


def load_network(path: Path) -> Optional[NetworkSettings]:
    if not path.exists():
        return None
    try:
        return NetworkSettings.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValidationError) as error:
        raise ValueError(f"Invalid network settings in {path}: {error}") from error


def apply_network(
    network: NetworkSettings,
    settings: AppConfig,
    patch: Patch,
    library: dict[str, FixtureDefinition],
) -> tuple[AppConfig, Patch]:
    if network.universe not in settings.universes:
        raise ValueError(f"Universe {network.universe} is not configured in app.json.")
    entries = [fixture.patch.model_copy(update={"universe": network.universe}) for fixture in patch.fixtures]
    moved = build_patch(entries, library, settings.universes)
    data = settings.model_dump()
    if data["ola"] is not None:
        data["ola"]["allowed_universes"] = [network.universe]
    return AppConfig.validate_configuration(data), moved


class NetworkStore:
    def __init__(
        self, path: Path, settings: AppConfig, patch: Patch, library: dict[str, FixtureDefinition],
        active: Optional[NetworkSettings], interface_hint: Optional[str] = None,
    ) -> None:
        self.path = path
        self.settings = settings
        self.patch = patch
        self.library = library
        self.active = active
        self.interface_hint = interface_hint
        self._lock = RLock()

    def saved(self) -> Optional[NetworkSettings]:
        with self._lock:
            return load_network(self.path)

    def save(self, network: NetworkSettings) -> None:
        with self._lock:
            apply_network(network, self.settings, self.patch, self.library)
            try:
                write_json_atomic(self.path, network.model_dump(mode="json"))
            except OSError as error:
                raise ValueError(f"Could not save network settings to {self.path}: {error}") from error

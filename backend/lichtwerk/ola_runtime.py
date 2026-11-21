"""Finding, configuring and starting the OLA daemon (`olad`) for the desktop app.

OLA stays an external program (Homebrew). The app only starts it when it is installed and not
already running, with its own config folder so the user's `~/.ola` is never touched.
"""

import logging
import os
import re
import shutil
import socket
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Optional

from fastapi import APIRouter
from pydantic import BaseModel

from .network_settings import NetworkSettings
from .output import OutputError

logger = logging.getLogger(__name__)

OLAD_CANDIDATES = (
    "/opt/homebrew/bin/olad",
    "/opt/homebrew/opt/ola/bin/olad",
    "/usr/local/bin/olad",
    "/usr/local/opt/ola/bin/olad",
)
OLA_HTTP_PORT = 9090
OLA_DOWNLOAD_URL = "https://www.openlighting.org/ola/getting-started/downloads/"
OLA_INSTALL_COMMAND = "brew install ola"


def find_olad(candidates: tuple[str, ...] = OLAD_CANDIDATES) -> Optional[str]:
    """Path of the `olad` program, or None. Dock apps have a minimal PATH, so check fixed places."""
    for candidate in candidates:
        if Path(candidate).is_file():
            return candidate
    return shutil.which("olad")


def olad_running(port: int = OLA_HTTP_PORT) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.3):
            return True
    except OSError:
        return False


def seed_ola_config(template_dir: Path, target_dir: Path) -> None:
    """Copy the bundled OLA config files that do not exist yet; never overwrite user edits."""
    target_dir.mkdir(parents=True, exist_ok=True)
    for source in template_dir.glob("*.conf"):
        destination = target_dir / source.name
        if not destination.exists():
            shutil.copy2(source, destination)


def configured_interface(config_dir: Path) -> Optional[str]:
    path = config_dir / "ola-artnet.conf"
    if not path.exists():
        return None
    contents = path.read_text(encoding="utf-8")
    values = re.findall(r"(?m)^ip\s*=\s*([^\r\n]+)$", contents)
    if len(values) != 1:
        raise ValueError(f"Expected exactly one Art-Net IP in {path}.")
    return values[0].strip()


def _write_config(path: Path, contents: str) -> None:
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            file.write(contents)
            file.flush()
            os.fsync(file.fileno())
        shutil.copy2(path, path.with_name(path.name + ".bak"))
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def prepare_owned_ola(config_dir: Path, settings: NetworkSettings) -> None:
    """Configure an OLA instance before starting it, preserving other output mappings."""
    artnet_path = config_dir / "ola-artnet.conf"
    ports_path = config_dir / "ola-port.conf"
    artnet = artnet_path.read_text(encoding="utf-8")
    ports = ports_path.read_text(encoding="utf-8")
    if not re.search(r"(?m)^net\s*=\s*0\s*$", artnet) or not re.search(
        r"(?m)^subnet\s*=\s*0\s*$", artnet
    ):
        raise ValueError("Network setup requires OLA Art-Net net 0 and subnet 0; check OLA configuration.")
    updated_artnet, count = re.subn(
        r"(?m)^ip\s*=\s*[^\r\n]*$", f"ip = {settings.interface_ip}", artnet
    )
    if count != 1:
        raise ValueError("OLA Art-Net configuration must contain exactly one interface IP.")
    port_counts = re.findall(r"(?m)^output_ports\s*=\s*(\d+)\s*$", artnet)
    if len(port_counts) != 1 or not 1 <= int(port_counts[0]) <= 4:
        raise ValueError("OLA Art-Net configuration must specify 1 to 4 output ports.")
    port_count = int(port_counts[0])
    matches = re.findall(r"(?m)^2-1-O-(\d+)\s*=\s*([^\r\n]*)$", ports)
    if not matches or any(int(port) >= port_count or not universe.strip().isdigit() for port, universe in matches):
        raise ValueError("Unrecognised OLA Art-Net output mappings; configure the universe in OLA.")
    mapped = {int(port): int(universe.strip()) for port, universe in matches}
    if len(matches) != len(mapped):
        raise ValueError("OLA Art-Net output mappings contain duplicate ports.")
    if settings.universe not in mapped.values():
        free = next((port for port in range(port_count) if port not in mapped), None)
        if free is None:
            raise ValueError("No free OLA Art-Net output port; configure the universe in OLA first.")
        ports = ports.rstrip("\n") + f"\n2-1-O-{free} = {settings.universe}\n"
    if updated_artnet != artnet:
        _write_config(artnet_path, updated_artnet)
    if ports != ports_path.read_text(encoding="utf-8"):
        _write_config(ports_path, ports)


def _artnet_device(settings: NetworkSettings) -> int:
    olad = find_olad()
    utility = Path(olad).with_name("ola_dev_info") if olad else None
    if utility is None or not utility.is_file():
        raise OutputError("Cannot check OLA's Art-Net mapping: ola_dev_info is unavailable.")
    try:
        result = subprocess.run(
            [str(utility), "-p", "2"], capture_output=True, text=True, timeout=3, check=True
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise OutputError(f"Cannot check OLA's Art-Net mapping: {error}") from error
    devices = re.split(r"(?m)(?=^Device \d+: )", result.stdout)
    matching = [device for device in devices if re.search(
        rf"(?m)^Device \d+: ArtNet \[{re.escape(settings.interface_ip)}\]\s*$", device
    )]
    expected_port = re.compile(
        rf"^\s*port \d+, OUT ArtNet Universe 0:0:{settings.universe}, "
        rf"patched to universe {settings.universe}(?:,|$)", re.MULTILINE
    )
    if len(matching) != 1 or not expected_port.search(matching[0]):
        raise OutputError(
            f"OLA is not configured for interface {settings.interface_ip} and Art-Net/OLA universe "
            f"{settings.universe}. Configure the running OLA instance, then use Retry output."
        )
    match = re.match(r"Device (\d+):", matching[0])
    if match is None:
        raise OutputError("Could not identify the OLA Art-Net device.")
    return int(match.group(1))


def verify_ola_network(settings: NetworkSettings) -> None:
    """Refuse output if a running OLA is not using the selected interface and mapping."""
    _artnet_device(settings)


def discovered_receivers(settings: NetworkSettings) -> list[str]:
    device = _artnet_device(settings)
    olad = find_olad()
    utility = Path(olad).with_name("ola_artnet") if olad else None
    if utility is None or not utility.is_file():
        raise OutputError("Cannot check Art-Net discovery: ola_artnet is unavailable.")
    try:
        result = subprocess.run(
            [str(utility), "-d", str(device), "-u", str(settings.universe)],
            capture_output=True, text=True, timeout=3, check=True,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise OutputError(f"Cannot check Art-Net discovery: {error}") from error
    return [line.strip() for line in result.stdout.splitlines() if line.strip()]


def start_olad(config_dir: Path, olad: Optional[str] = None, wait_seconds: float = 6.0) -> Optional[subprocess.Popen]:
    """Start olad unless one is already running. Returns the child process we own, if any."""
    if olad_running():
        logger.info("olad already running on port %s; using it.", OLA_HTTP_PORT)
        return None
    olad = olad or find_olad()
    if olad is None:
        logger.warning("olad is not installed; DMX output stays unavailable.")
        return None
    log_file = open(config_dir / "olad.log", "ab")
    process = subprocess.Popen(
        [olad, "-c", str(config_dir), "--no-http-quit", "--no-register-with-dns-sd"],
        stdout=log_file, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
    )
    deadline = time.monotonic() + wait_seconds
    while time.monotonic() < deadline and process.poll() is None:
        if olad_running():
            logger.info("Started olad (pid %s) with config %s.", process.pid, config_dir)
            return process
        time.sleep(0.1)
    logger.error("olad did not become ready (exit code %s). See %s.", process.poll(), config_dir / "olad.log")
    return process if process.poll() is None else None


def stop_olad(process: Optional[subprocess.Popen]) -> None:
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=3)
    except subprocess.TimeoutExpired:
        process.kill()


class OlaSetupStatus(BaseModel):
    installed: bool
    running: bool
    install_command: str = OLA_INSTALL_COMMAND
    download_url: str = OLA_DOWNLOAD_URL


def build_router() -> APIRouter:
    router = APIRouter()

    @router.get("/api/ola/setup", response_model=OlaSetupStatus)
    def ola_setup() -> OlaSetupStatus:
        return OlaSetupStatus(installed=find_olad() is not None, running=olad_running())

    return router

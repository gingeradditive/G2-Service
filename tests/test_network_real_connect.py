"""`NmcliNetworkService.wifi_connect` con un `nmcli` finto: quali argomenti riceve.

Conta soprattutto il caso della rete nascosta: senza `hidden yes` nmcli cerca lo SSID solo
nella scansione, dove una rete nascosta non compare mai, e la connessione fallisce sempre.
"""

import asyncio
from pathlib import Path

import pytest

from src.errors import JobFailure
from src.services.network import real
from src.services.system import CommandResult
from src.settings import Settings

_SCAN = "*:88:WPA2:5180 MHz:Ginger-Lab\n :45:WPA2:2422 MHz:\n"


class _FakeNmcli:
    """Risponde alle chiamate che `wifi_connect` fa e le registra."""

    def __init__(self, connect_result: CommandResult | None = None) -> None:
        self.calls: list[tuple[str, ...]] = []
        self._connect_result = connect_result

    async def __call__(self, *args: str, **_: object) -> CommandResult:
        self.calls.append(args)
        if "connection" in args and "show" in args:
            return CommandResult(args, 0, "", "")  # nessun profilo salvato
        if "list" in args:
            return CommandResult(args, 0, _SCAN, "")
        if "connect" in args and self._connect_result is not None:
            return self._connect_result
        return CommandResult(args, 0, "", "")

    def connect_args(self) -> tuple[str, ...]:
        return next(c for c in self.calls if "connect" in c and "wifi" in c)


def _service() -> real.NmcliNetworkService:
    tmp = Path("/nonexistent")
    return real.NmcliNetworkService(
        Settings(
            host="127.0.0.1",
            port=8000,
            mock=False,
            mock_scenario=None,
            etc_dir=tmp,
            printer_data_dir=tmp,
            media_dir=tmp,
        )
    )


def _connect(monkeypatch, fake: _FakeNmcli, ssid: str, password: str | None):
    monkeypatch.setattr(real, "nmcli", fake)
    return asyncio.run(_service().wifi_connect(ssid, password))


def test_rete_visibile_senza_hidden(monkeypatch):
    fake = _FakeNmcli()
    _connect(monkeypatch, fake, "Ginger-Lab", "segreta1")
    args = fake.connect_args()
    assert "hidden" not in args
    assert args[args.index("password") + 1] == "segreta1"


def test_rete_nascosta_con_password(monkeypatch):
    fake = _FakeNmcli()
    _connect(monkeypatch, fake, "Ginger-Nascosta", "segreta1")
    args = fake.connect_args()
    assert args[args.index("hidden") + 1] == "yes"
    assert args[args.index("password") + 1] == "segreta1"
    # `ifname` va in fondo, dopo le opzioni della rete.
    assert args[-2:] == ("ifname", "wlan0")


def test_rete_nascosta_aperta(monkeypatch):
    fake = _FakeNmcli()
    _connect(monkeypatch, fake, "Ginger-Nascosta", None)
    args = fake.connect_args()
    assert "hidden" in args
    assert "password" not in args


def test_rete_nascosta_che_non_risponde_e_not_found(monkeypatch):
    failed = CommandResult(
        (),
        4,
        "",
        "Error: Connection activation failed: The Wi-Fi network could not be found.",
    )
    fake = _FakeNmcli(connect_result=failed)
    with pytest.raises(JobFailure) as error:
        _connect(monkeypatch, fake, "Ginger-Nascosta", "segreta1")
    assert error.value.code == "WIFI_NETWORK_NOT_FOUND"

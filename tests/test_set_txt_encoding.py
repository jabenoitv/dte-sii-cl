"""El Set de Pruebas del SII viene en ISO-8859-1: leerlo como UTF-8 con errors='replace' dejaba 'Caj?n' y el SII
rechazó el Set Básico 5199165 (23-11-2026). Estas pruebas fijan la lectura correcta en ambos encodings."""
from pathlib import Path

import pytest

from dte_sii.cli_certificar import _leer_set_txt, _parse_folios

TEXTO = "ITEM\tCANTIDAD\nCajón AFECTO\t148\nPañuelo AFECTO\t527\n"


@pytest.mark.parametrize("encoding", ["latin-1", "utf-8"])
def test_leer_set_txt_conserva_tildes(tmp_path: Path, encoding: str):
    p = tmp_path / "set.txt"
    p.write_bytes(TEXTO.encode(encoding))
    leido = _leer_set_txt(p)
    assert "Cajón AFECTO" in leido and "Pañuelo AFECTO" in leido
    assert "?" not in leido and "\ufffd" not in leido


def test_parse_folios():
    assert _parse_folios("33=10,61=6,56=4") == {33: 10, 61: 6, 56: 4}
    assert _parse_folios("") is None

"""Pruebas unitarias para conectores_chile (SII RCV sandbox y Mercado Público)."""
from __future__ import annotations

import os
import unittest
from unittest.mock import MagicMock, patch

from conectores_chile.mercadopublico import ConectorMercadoPublico
from conectores_chile.sii import ConectorRCV, limpiar_rut


class TestConectoresChile(unittest.TestCase):
    def test_limpiar_rut(self):
        self.assertEqual(limpiar_rut("76.111.111-6"), ("76111111", "6"))
        self.assertEqual(limpiar_rut("60803000-k"), ("60803000", "K"))

    def test_rcv_sandbox_resumen_y_detalle(self):
        cli = ConectorRCV(sandbox=True)
        res = cli.obtener_resumen(rut="76.111.111-6", periodo="202611", operacion="COMPRA")
        self.assertIn("totales", res)
        self.assertGreater(res["totales"]["total_documentos"], 0)
        det = cli.obtener_detalle(rut="76.111.111-6", periodo="202611", operacion="COMPRA")
        self.assertIn("documentos", det)
        self.assertGreater(len(det["documentos"]), 0)
        self.assertIn("semaforo_8dias", det["documentos"][0])

    def test_mercadopublico_exige_ticket(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(ValueError):
                ConectorMercadoPublico()

    def test_mercadopublico_filtra_respuesta(self):
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "Cantidad": 2,
            "Listado": [
                {"CodigoExterno": "100-1-L126", "Nombre": "Servicio de climatización", "CodigoEstado": 5, "FechaCierre": "2026-12-10"},
                {"CodigoExterno": "200-2-L126", "Nombre": "Insumos de oficina", "CodigoEstado": 5, "FechaCierre": "2026-12-12"},
            ],
        }
        mock_client = MagicMock()
        mock_client.__enter__.return_value.get.return_value = mock_resp

        with patch("conectores_chile.mercadopublico.licitaciones.httpx.Client", return_value=mock_client):
            mp = ConectorMercadoPublico(ticket="DEMO-TICKET-SIN-SECRETO")
            out = mp.buscar_licitaciones_dia(fecha_ddmmyyyy="01122026", termino_filtro="climatización")
        self.assertEqual(out["cantidad_resultado"], 1)
        self.assertEqual(out["licitaciones"][0]["codigo_externo"], "100-1-L126")


if __name__ == "__main__":
    unittest.main()

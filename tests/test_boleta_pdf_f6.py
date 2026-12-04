"""Tests del voucher PDF de boleta (F6), offline. Genera el PDF con el TED en PDF417 y verifica el archivo."""
from __future__ import annotations

import io
import unittest

import pypdf

from dte_sii import (
    BoletaElectronica,
    CertFirma,
    EmisorDTE,
    ItemDetalle,
    ReceptorBoleta,
    construir_boleta,
    renderizar_boleta_pdf,
)
from dte_sii.caf import generar_caf_prueba
from dte_sii.pdf_dte import extraer_ted_plano_para_pdf417


class TestBoletaPDF(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.emisor = EmisorDTE(
            rut="76.111.111-6",
            razon_social="EMPRESA DEMO SPA",
            giro="VENTA Y REPARACION DE BOMBAS DE AGUA",
            actecos=[620100],
            direccion_origen="AV. EJEMPLO 100",
            comuna_origen="RANCAGUA",
            ciudad_origen="RANCAGUA",
        )
        cls.cert = CertFirma.generar_autofirmado_prueba(rut_firmante="11111111-1")
        _, cls.caf39 = generar_caf_prueba(rut_emisor="76111111-6", tipo_dte=39, folio_desde=1, folio_hasta=100)
        _, cls.caf41 = generar_caf_prueba(rut_emisor="76111111-6", tipo_dte=41, folio_desde=1, folio_hasta=100)

    def _pdf_de(self, bol: BoletaElectronica, caf) -> bytes:
        dte = construir_boleta(bol, caf=caf, cert=self.cert)
        return renderizar_boleta_pdf(bol, dte)

    def test_boleta_39_genera_pdf_valido(self):
        bol = BoletaElectronica(
            tipo_dte=39, folio=1, fecha_emision="2026-12-04", emisor=self.emisor,
            items=[
                ItemDetalle(nombre="Mantencion bomba sumergible 5HP de pozo profundo", cantidad=1, precio_unitario=59500),
                ItemDetalle(nombre="Cable sumergible", cantidad=10, precio_unitario=4760),
            ],
        )
        pdf = self._pdf_de(bol, self.caf39)
        self.assertTrue(pdf.startswith(b"%PDF"))
        self.assertGreater(len(pdf), 1500)
        lector = pypdf.PdfReader(io.BytesIO(pdf))
        self.assertEqual(len(lector.pages), 1)  # voucher = una sola página, sin cedible

    def test_boleta_41_exenta_genera_pdf(self):
        bol = BoletaElectronica(
            tipo_dte=41, folio=2, fecha_emision="2026-12-04", emisor=self.emisor,
            items=[ItemDetalle(nombre="Servicio exento", cantidad=1, precio_unitario=50000)],
        )
        pdf = self._pdf_de(bol, self.caf41)
        self.assertTrue(pdf.startswith(b"%PDF"))

    def test_el_pdf_lleva_el_ted_del_documento(self):
        bol = BoletaElectronica(
            tipo_dte=39, folio=3, fecha_emision="2026-12-04", emisor=self.emisor,
            receptor=ReceptorBoleta(rut="76.222.222-1", razon_social="CLIENTE IDENTIFICADO SPA"),
            items=[ItemDetalle(nombre="Servicio", cantidad=1, precio_unitario=11900)],
        )
        dte = construir_boleta(bol, caf=self.caf39, cert=self.cert)
        # El TED que va al PDF417 debe existir y extraerse del propio <DTE> de la boleta.
        ted = extraer_ted_plano_para_pdf417(dte)
        self.assertIn("<TED", ted)
        self.assertIn("<TD>39</TD>", ted)
        pdf = renderizar_boleta_pdf(bol, dte)
        self.assertTrue(pdf.startswith(b"%PDF"))


if __name__ == "__main__":
    unittest.main()

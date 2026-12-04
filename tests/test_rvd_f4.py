"""Tests golden del RVD / Reporte de Ventas Diarias (F4): <ConsumoFolios> validado contra ConsumoFolio_v10.xsd.

Todo offline, cero red. Verifica el resumen por tipo (montos, folios, rangos contiguos), la validación
contra el XSD oficial y la firma XMLDSig sobre <DocumentoConsumoFolios>. El envío al SII es supervisado.
"""
from __future__ import annotations

import unittest

from dte_sii import (
    BoletaElectronica,
    CertFirma,
    EmisorDTE,
    ItemDetalle,
    ResumenConsumo,
    construir_consumo_folios,
    construir_rvd_desde_boletas,
    resumir_boletas,
    validar_contra_xsd,
    verificar_firma_xmldsig,
)
from dte_sii.modelos import ErrorValidacionDTE
from dte_sii.rvd import _rangos_contiguos

XSD_RVD = "ConsumoFolio_v10.xsd"


class TestRVD(unittest.TestCase):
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

    @staticmethod
    def _boleta(tipo: int, folio: int, precio: int) -> BoletaElectronica:
        return BoletaElectronica(
            tipo_dte=tipo, folio=folio, fecha_emision="2026-12-04", emisor=TestRVD.emisor,
            items=[ItemDetalle(nombre="Item", cantidad=1, precio_unitario=precio)],
        )

    # --- rangos contiguos ---
    def test_rangos_contiguos(self):
        self.assertEqual(_rangos_contiguos([1, 2, 3, 5, 8, 9]), [(1, 3), (5, 5), (8, 9)])
        self.assertEqual(_rangos_contiguos([]), [])
        self.assertEqual(_rangos_contiguos([7]), [(7, 7)])

    # --- resumen por tipo a partir de boletas ---
    def test_resumir_boletas_39(self):
        boletas = [self._boleta(39, 1, 11900), self._boleta(39, 2, 11900), self._boleta(39, 3, 23800)]
        resumenes = resumir_boletas(boletas)
        self.assertEqual(len(resumenes), 1)
        r = resumenes[0]
        self.assertEqual(r.tipo_documento, 39)
        self.assertEqual(r.folios_emitidos, 3)
        self.assertEqual(r.folios_utilizados, 3)
        self.assertEqual(r.mnt_total, 11900 + 11900 + 23800)
        self.assertEqual(r.mnt_neto, 10000 + 10000 + 20000)
        self.assertEqual(r.mnt_iva, 1900 + 1900 + 3800)
        self.assertEqual(r.rangos_utilizados, [(1, 3)])

    # --- RVD de boletas 39 valida contra el XSD ---
    def test_rvd_39_valida_xsd(self):
        boletas = [self._boleta(39, 1, 11900), self._boleta(39, 2, 5950)]
        rvd = construir_rvd_desde_boletas(
            boletas, rut_emisor="76111111-6", rut_envia="11111111-1", fecha="2026-12-04", cert=self.cert
        )
        ok, errores = validar_contra_xsd(rvd, XSD_RVD)
        self.assertTrue(ok, f"RVD 39 inválido contra XSD: {errores}")
        self.assertTrue(verificar_firma_xmldsig(rvd, "DocumentoConsumoFolios"))

    # --- RVD mixto 39 + 41 => 2 Resumen ---
    def test_rvd_mixto_39_41_valida_xsd(self):
        boletas = [self._boleta(39, 1, 11900), self._boleta(41, 10, 5000), self._boleta(41, 11, 3000)]
        rvd = construir_rvd_desde_boletas(
            boletas, rut_emisor="76111111-6", rut_envia="11111111-1", fecha="2026-12-04", cert=self.cert
        )
        self.assertEqual(rvd.count("<Resumen>"), 2)
        self.assertIn("<TipoDocumento>41</TipoDocumento>", rvd)
        # La boleta exenta no lleva IVA en su resumen
        bloque_41 = rvd.split("<TipoDocumento>41</TipoDocumento>", 1)[1].split("</Resumen>", 1)[0]
        self.assertNotIn("<MntIva>", bloque_41)
        self.assertIn("<MntExento>", bloque_41)
        ok, errores = validar_contra_xsd(rvd, XSD_RVD)
        self.assertTrue(ok, f"RVD mixto inválido contra XSD: {errores}")

    # --- construcción desde resúmenes explícitos ---
    def test_construir_desde_resumenes_explicitos(self):
        resumenes = [
            ResumenConsumo(tipo_documento=39, folios_emitidos=5, mnt_total=119000,
                           mnt_neto=100000, mnt_iva=19000, tasa_iva=19.0, rangos_utilizados=[(1, 5)]),
        ]
        rvd = construir_consumo_folios(
            resumenes, rut_emisor="76111111-6", rut_envia="11111111-1",
            fecha="2026-12-04", sec_envio=1, cert=self.cert,
        )
        ok, errores = validar_contra_xsd(rvd, XSD_RVD)
        self.assertTrue(ok, f"RVD explícito inválido contra XSD: {errores}")

    # --- validaciones ---
    def test_rechaza_tipo_invalido(self):
        with self.assertRaises(ErrorValidacionDTE):
            ResumenConsumo(tipo_documento=33, folios_emitidos=1, mnt_total=1000)

    def test_rechaza_mas_de_tres_resumenes(self):
        resumenes = [
            ResumenConsumo(tipo_documento=39, folios_emitidos=1, mnt_total=1000),
            ResumenConsumo(tipo_documento=41, folios_emitidos=1, mnt_total=1000),
            ResumenConsumo(tipo_documento=61, folios_emitidos=1, mnt_total=1000),
            ResumenConsumo(tipo_documento=39, folios_emitidos=1, mnt_total=1000),
        ]
        from dte_sii import ErrorDTE
        with self.assertRaises(ErrorDTE):
            construir_consumo_folios(resumenes, rut_emisor="76111111-6", rut_envia="11111111-1", fecha="2026-12-04")


if __name__ == "__main__":
    unittest.main()

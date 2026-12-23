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

    def test_rvd_es_obligatorio_y_guardia_reparo_250_cliente_sii(self):
        from dte_sii import ClienteSII, ErrorClienteSII, rvd_es_obligatorio

        self.assertTrue(rvd_es_obligatorio("2022-07-31"))
        self.assertFalse(rvd_es_obligatorio("2022-08-01"))
        self.assertFalse(rvd_es_obligatorio("2026-12-16"))

        boletas = [self._boleta(39, 1, 11900)]
        rvd_post = construir_rvd_desde_boletas(
            boletas, rut_emisor="76111111-6", rut_envia="11111111-1", fecha="2026-12-16", cert=self.cert
        )
        llamadas_red = []

        def fake_http(url, data, headers, timeout):
            llamadas_red.append(url)
            return b"<RECEPCIONDTE><STATUS>0</STATUS><TRACKID>998877</TRACKID></RECEPCIONDTE>"

        cli = ClienteSII(ambiente="certificacion", min_intervalo_seg=0, transporte_http=fake_http)
        with self.assertRaises(ErrorClienteSII) as ctx:
            cli.enviar_envio_dte("11111111-1", "76111111-6", rvd_post, token="TK1")
        self.assertIn("250", str(ctx.exception))
        self.assertEqual(llamadas_red, [])

        # Si se autoriza explícitamente para un caso legado, pasa el guardia
        res_ok = cli.enviar_envio_dte(
            "11111111-1",
            "76111111-6",
            rvd_post,
            token="TK1",
            permitir_rvd_post_202208=True,
        )
        self.assertEqual(res_ok.track_id, "998877")
        self.assertEqual(len(llamadas_red), 1)

    def test_caf_validar_ambiente_idk_100_vs_300(self):
        import tempfile
        from dte_sii import AlmacenCAF, ErrorCAF, parsear_caf_xml
        from dte_sii.caf import generar_caf_prueba

        xml_100, _ = generar_caf_prueba(rut_emisor="78533662-3", tipo_dte=39, folio_desde=1, folio_hasta=50)
        caf_cert = parsear_caf_xml(xml_100)
        self.assertEqual(caf_cert.idk, 100)
        self.assertFalse(caf_cert.es_produccion)
        caf_cert.validar_ambiente("certificacion")
        with self.assertRaises(ErrorCAF):
            caf_cert.validar_ambiente("produccion")

        xml_300 = xml_100.replace("<IDK>100</IDK>", "<IDK>300</IDK>")
        caf_prod = parsear_caf_xml(xml_300)
        self.assertEqual(caf_prod.idk, 300)
        self.assertTrue(caf_prod.es_produccion)
        caf_prod.validar_ambiente("produccion")
        with self.assertRaises(ErrorCAF):
            caf_prod.validar_ambiente("certificacion")

        with tempfile.TemporaryDirectory() as tmp:
            alm = AlmacenCAF(f"{tmp}/folios.db")
            with self.assertRaises(ErrorCAF):
                alm.cargar_caf(xml_100, ambiente_esperado="produccion")
            alm.cargar_caf(xml_300, ambiente_esperado="produccion")
            folio, info = alm.asignar_siguiente_folio(
                "78533662-3", 39, rut_receptor="66666666-6", monto_total=9990, ambiente_esperado="produccion"
            )
            self.assertEqual(folio, 1)
            self.assertTrue(info.es_produccion)


if __name__ == "__main__":
    unittest.main()

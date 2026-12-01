"""Suite de pruebas del motor propio de Facturación Electrónica SII DTE (Fase F1 — JBV Montajes SpA)."""
from __future__ import annotations

import tempfile
import unittest
from datetime import date
from pathlib import Path

import pypdf

from dte_sii import (
    AlmacenCAF,
    CertFirma,
    ChoferTransporte,
    DatosTransporte,
    DescuentoRecargoGlobal,
    DocumentoDTE,
    EmisorDTE,
    ErrorCAF,
    ItemDetalle,
    ReceptorDTE,
    ReferenciaDTE,
    construir_dte,
    construir_envio_dte,
    generar_pdf417_png_bytes,
    normalizar_rut,
    renderizar_pdf_dte,
    validar_contra_xsd,
    validar_rut,
    verificar_firma_xmldsig,
    verificar_ted_xml,
)
from dte_sii.caf import generar_caf_prueba
from dte_sii.modelos import ErrorValidacionDTE


class TestMotorDTESII(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.emisor_jbv = EmisorDTE(
            rut="76.111.111-6",
            razon_social="EMPRESA DEMO SPA",
            giro="ACTIVIDADES DE PROGRAMACION INFORMATICA Y MONTAJES INDUSTRIALES",
            actecos=[620100, 631100],
            direccion_origen="AV. EJEMPLO 100",
            comuna_origen="RANCAGUA",
            ciudad_origen="RANCAGUA",
            correo="contacto@jbvmontajes.cl",
        )
        cls.receptor_bb = ReceptorDTE(
            rut="76.222.222-1",
            razon_social="EMPRESA RECEPTORA DEMO S.A.",
            giro="VENTA Y REPARACION DE BOMBAS DE AGUA E HIDRAULICA",
            direccion="AV. SANTA MARIA 2450",
            comuna="SANTIAGO",
            ciudad="SANTIAGO",
        )
        cls.cert = CertFirma.generar_autofirmado_prueba(rut_firmante="11111111-1")

    def test_validacion_rut_modulo11(self):
        self.assertEqual(normalizar_rut("76.111.111-6"), "76111111-6")
        self.assertEqual(normalizar_rut("76.222.222-1"), "76222222-1")
        self.assertEqual(normalizar_rut("60.803.000-k"), "60803000-K")
        self.assertFalse(validar_rut("76.111.111-9"))
        with self.assertRaises(ErrorValidacionDTE):
            normalizar_rut("76.111.111-0")

    def test_cuadratura_aritmetica_detalle_y_descuento_global(self):
        with self.assertRaises(ErrorValidacionDTE):
            ItemDetalle(nombre="Bomba sumergible 5HP", cantidad=2, precio_unitario=100000, monto_item=150000)

        doc = DocumentoDTE(
            tipo_dte=33,
            folio=1,
            fecha_emision="2026-11-18",
            emisor=self.emisor_jbv,
            receptor=self.receptor_bb,
            items=[
                ItemDetalle(nombre="Servicio API DTE & Conectores SII", cantidad=1, precio_unitario=200000),
                ItemDetalle(nombre="Soporte Técnico Mensual", cantidad=2, precio_unitario=50000),
            ],
            descuentos_recargos=[
                DescuentoRecargoGlobal(tipo_movimiento="D", tipo_valor="%", valor=10, glosa="Descuento lanzamiento"),
            ],
        )
        tot = doc.calcular_totales()
        # Neto bruto = 300.000; menos 10% = 270.000; IVA 19% = 51.300; Total = 321.300
        self.assertEqual(tot["MntNeto"], 270000)
        self.assertEqual(tot["IVA"], 51300)
        self.assertEqual(tot["MntTotal"], 321300)

    def test_factura_33_completa_ted_firma_xsd_y_pdf(self):
        _, caf33 = generar_caf_prueba(rut_emisor=self.emisor_jbv.rut, tipo_dte=33, folio_desde=1, folio_hasta=50)
        doc33 = DocumentoDTE(
            tipo_dte=33,
            folio=10,
            fecha_emision="2026-11-18",
            emisor=self.emisor_jbv,
            receptor=self.receptor_bb,
            items=[
                ItemDetalle(
                    codigo_tipo="INT1",
                    codigo_valor="API-SII-01",
                    nombre="Suscripción Mensual Motor DTE & Conectores A&B <Chile>",
                    cantidad=1,
                    unidad="MES",
                    precio_unitario=250000,
                ),
            ],
            referencias=[
                ReferenciaDTE(tipo_doc_ref="801", folio_ref="OC-2026-991", fecha_ref="2026-11-15", razon_ref="Orden de Compra"),
            ],
        )
        dte_xml = construir_dte(doc33, caf33, cert=self.cert, timestamp_firma="2026-11-18T10:30:00")
        self.assertTrue(verificar_ted_xml(dte_xml))
        self.assertTrue(verificar_firma_xmldsig(dte_xml, "Documento"))

        envio_xml = construir_envio_dte(
            [dte_xml],
            rut_emisor=self.emisor_jbv.rut,
            rut_envia="11111111-1",
            fch_resol="2026-11-18",
            nro_resol=0,
            cert=self.cert,
            timestamp_firma_env="2026-11-18T10:30:05",
        )
        ok_xsd, errores = validar_contra_xsd(envio_xml, "EnvioDTE_v10.xsd")
        self.assertTrue(ok_xsd, f"Errores XSD en Factura 33: {errores}")
        self.assertTrue(verificar_firma_xmldsig(envio_xml, "Documento"))
        self.assertTrue(verificar_firma_xmldsig(envio_xml, "SetDTE"))

        # Verificar generación de PDF417 y PDF tributario con copia CEDIBLE
        png_bytes = generar_pdf417_png_bytes(dte_xml)
        self.assertTrue(png_bytes.startswith(b"\x89PNG"))
        with tempfile.TemporaryDirectory() as tmp:
            ruta_pdf = Path(tmp) / "F10T33.pdf"
            pdf_bytes = renderizar_pdf_dte(doc33, dte_xml, ruta_salida=ruta_pdf, incluir_cedible=True)
            self.assertGreater(len(pdf_bytes), 4000)
            lector = pypdf.PdfReader(str(ruta_pdf))
            self.assertEqual(len(lector.pages), 2)
            txt_p1 = lector.pages[0].extract_text()
            txt_p2 = lector.pages[1].extract_text()
            self.assertIn("FACTURA ELECTRÓNICA", txt_p1)
            self.assertIn("N° 10", txt_p1)
            self.assertIn("CEDIBLE", txt_p2)

            # Muestras impresas desde el EnvioDTE ya emitido: una página por archivo, TED intacto, RUT con puntos.
            from dte_sii.muestras import documento_desde_dte_xml, dtes_de_envio, generar_muestras

            ruta_env = Path(tmp) / "Envio.xml"
            ruta_env.write_bytes(envio_xml if isinstance(envio_xml, bytes) else envio_xml.encode("iso-8859-1"))
            dtes = dtes_de_envio(ruta_env.read_bytes())
            self.assertIn((33, 10), dtes)
            self.assertEqual(documento_desde_dte_xml(dtes[(33, 10)]).calcular_totales()["MntTotal"],
                             doc33.calcular_totales()["MntTotal"])
            rutas = generar_muestras([(ruta_env, None)], Path(tmp) / "muestras")
            self.assertEqual([r.name for r in rutas], ["DTE_33_F10.pdf", "DTE_33_F10_CEDIBLE.pdf"])
            for r in rutas:
                lector = pypdf.PdfReader(str(r))
                self.assertEqual(len(lector.pages), 1)
                self.assertIn("76.111.111-6", lector.pages[0].extract_text())
            self.assertNotIn("CEDIBLE", pypdf.PdfReader(str(rutas[0])).pages[0].extract_text())

    def test_guia_despacho_52_con_transporte_res_ex_144_2026_valida_xsd(self):
        _, caf52 = generar_caf_prueba(rut_emisor=self.emisor_jbv.rut, tipo_dte=52, folio_desde=1, folio_hasta=50)
        doc52 = DocumentoDTE(
            tipo_dte=52,
            folio=1,
            fecha_emision="2026-11-18",
            emisor=self.emisor_jbv,
            receptor=self.receptor_bb,
            tipo_despacho=2,
            ind_traslado=1,  # Operación constituye venta
            transporte=DatosTransporte(
                patente="ABCD12",
                patente_carro="CR9988",
                rut_transportista=self.emisor_jbv.rut,
                chofer=ChoferTransporte(rut_chofer="11.111.111-1", nombre_chofer="CARLOS SOTO"),
                direccion_destino="FUNDO SAN PEDRO KM 12",
                comuna_destino="MELIPILLA",
                ciudad_destino="MELIPILLA",
                fecha_salida="2026-11-18",
                hora_salida="08:30:00",
                fecha_llegada="2026-11-18",
            ),
            items=[
                ItemDetalle(
                    codigo_tipo="INT1",
                    codigo_valor="SHAKTI-QF-15",
                    nombre="Motobomba sumergible 6 pulgadas 15HP",
                    cantidad=1,
                    unidad="UN",
                    precio_unitario=1850000,
                ),
            ],
        )
        dte52 = construir_dte(doc52, caf52, cert=self.cert)
        envio52 = construir_envio_dte([dte52], rut_emisor=self.emisor_jbv.rut, rut_envia="11111111-1", cert=self.cert)
        ok_xsd, errores = validar_contra_xsd(envio52, "EnvioDTE_v10.xsd")
        self.assertTrue(ok_xsd, f"Errores XSD en Guía 52: {errores}")
        self.assertIn("<PatenteCarro>CR9988</PatenteCarro>", envio52)
        self.assertIn("<FchSalida>2026-11-18</FchSalida>", envio52)
        self.assertIn("<HraSalida>08:30:00</HraSalida>", envio52)

    def test_nota_credito_61_y_nota_debito_56_validan_xsd(self):
        _, caf61 = generar_caf_prueba(rut_emisor=self.emisor_jbv.rut, tipo_dte=61, folio_desde=1, folio_hasta=20)
        _, caf56 = generar_caf_prueba(rut_emisor=self.emisor_jbv.rut, tipo_dte=56, folio_desde=1, folio_hasta=20)

        doc61 = DocumentoDTE(
            tipo_dte=61,
            folio=1,
            fecha_emision="2026-11-18",
            emisor=self.emisor_jbv,
            receptor=self.receptor_bb,
            items=[ItemDetalle(nombre="Anulación Factura Folio 10", cantidad=1, precio_unitario=250000)],
            referencias=[
                ReferenciaDTE(
                    tipo_doc_ref="33",
                    folio_ref="10",
                    fecha_ref="2026-11-18",
                    cod_ref=1,
                    razon_ref="Anula factura por cambio de orden de compra",
                ),
            ],
        )
        doc56 = DocumentoDTE(
            tipo_dte=56,
            folio=1,
            fecha_emision="2026-11-18",
            emisor=self.emisor_jbv,
            receptor=self.receptor_bb,
            items=[ItemDetalle(nombre="Diferencia de precio ítem 1", cantidad=1, precio_unitario=30000)],
            referencias=[
                ReferenciaDTE(
                    tipo_doc_ref="33",
                    folio_ref="10",
                    fecha_ref="2026-11-18",
                    cod_ref=3,
                    razon_ref="Corrige monto facturado",
                ),
            ],
        )
        dte61 = construir_dte(doc61, caf61, cert=self.cert)
        dte56 = construir_dte(doc56, caf56, cert=self.cert)
        envio_mixto = construir_envio_dte([dte61, dte56], rut_emisor=self.emisor_jbv.rut, rut_envia="11111111-1", cert=self.cert)
        ok_xsd, errores = validar_contra_xsd(envio_mixto, "EnvioDTE_v10.xsd")
        self.assertTrue(ok_xsd, f"Errores XSD en NC 61 + ND 56: {errores}")
        self.assertTrue(verificar_firma_xmldsig(envio_mixto, "SetDTE"))

    def test_almacen_caf_sqlite_asignacion_atomica_y_vencimiento_6_meses(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "caf_test.db"
            almacen = AlmacenCAF(db_path)
            xml_caf, _ = generar_caf_prueba(
                rut_emisor=self.emisor_jbv.rut,
                tipo_dte=33,
                folio_desde=101,
                folio_hasta=102,
                fecha_autorizacion="2026-11-01",
            )
            almacen.cargar_caf(xml_caf)

            # No debe permitir cargar un rango solapado
            with self.assertRaises(ErrorCAF):
                almacen.cargar_caf(xml_caf)

            f1, info1 = almacen.asignar_siguiente_folio(
                self.emisor_jbv.rut, 33, self.receptor_bb.rut, 119000, fecha_ref=date(2026, 11, 18)
            )
            f2, _ = almacen.asignar_siguiente_folio(
                self.emisor_jbv.rut, 33, self.receptor_bb.rut, 238000, fecha_ref=date(2026, 11, 18)
            )
            self.assertEqual((f1, f2), (101, 102))
            self.assertEqual(info1.folio_desde, 101)

            # Al agotar los 2 folios, debe lanzar ErrorCAF
            with self.assertRaises(ErrorCAF):
                almacen.asignar_siguiente_folio(
                    self.emisor_jbv.rut, 33, self.receptor_bb.rut, 119000, fecha_ref=date(2026, 11, 18)
                )

            # Si cargamos un CAF de hace más de 6 meses, debe rechazarse por vencimiento Res. Ex. 58/2017
            xml_viejo, _ = generar_caf_prueba(
                rut_emisor=self.emisor_jbv.rut,
                tipo_dte=33,
                folio_desde=200,
                folio_hasta=210,
                fecha_autorizacion="2026-01-01",
            )
            almacen.cargar_caf(xml_viejo)
            with self.assertRaises(ErrorCAF):
                almacen.asignar_siguiente_folio(
                    self.emisor_jbv.rut, 33, self.receptor_bb.rut, 119000, fecha_ref=date(2026, 11, 18)
                )
            estado = almacen.estado_stock(self.emisor_jbv.rut, 33, fecha_ref=date(2026, 11, 18))
            self.assertEqual(estado["folios_disponibles"], 0)
            self.assertEqual(estado["folios_vencidos_sin_uso"], 11)
            self.assertTrue(estado["alerta_stock_bajo"])


if __name__ == "__main__":
    unittest.main()

"""Tests golden de Boleta Electrónica (39 afecta / 41 exenta): construcción, TED, firma y validación XSD EnvioBOLETA_v11.

Frontera F1: todo offline. No hay red, no se toca el SII. El criterio de aceptación es que el sobre
<EnvioBOLETA> firmado valide contra el esquema oficial EnvioBOLETA_v11.xsd y que el TED y las firmas
XMLDSig (del <Documento> de cada boleta y del <SetDTE> del sobre) verifiquen criptográficamente.
"""
from __future__ import annotations

import unittest

from dte_sii import (
    BoletaElectronica,
    CertFirma,
    EmisorDTE,
    ItemDetalle,
    ReceptorBoleta,
    construir_boleta,
    construir_envio_boleta,
    validar_contra_xsd,
    verificar_firma_xmldsig,
    verificar_ted_xml,
)
from dte_sii.caf import generar_caf_prueba
from dte_sii.modelos import ErrorValidacionDTE

XSD_BOLETA = "EnvioBOLETA_v11.xsd"


class TestBoletaElectronica(unittest.TestCase):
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

    # --- F1: desglose de montos brutos (IVA incluido) ---
    def test_desglose_bruto_a_neto_iva(self):
        bol = BoletaElectronica(
            tipo_dte=39,
            folio=1,
            fecha_emision="2026-12-04",
            emisor=self.emisor,
            items=[ItemDetalle(nombre="Servicio de bombeo", cantidad=1, precio_unitario=11900)],
        )
        tot = bol.calcular_totales()
        self.assertEqual(tot["MntNeto"], 10000)
        self.assertEqual(tot["IVA"], 1900)
        self.assertEqual(tot["MntExe"], 0)
        self.assertEqual(tot["MntTotal"], 11900)
        # Tie-out exacto exigido por el SII: Neto + IVA + Exento == Total
        self.assertEqual(tot["MntNeto"] + tot["IVA"] + tot["MntExe"], tot["MntTotal"])

    # --- F1: boleta afecta (39) valida contra el XSD oficial ---
    def test_boleta_39_afecta_valida_xsd(self):
        bol = BoletaElectronica(
            tipo_dte=39,
            folio=7,
            fecha_emision="2026-12-04",
            emisor=self.emisor,
            items=[
                ItemDetalle(nombre="Mantencion bomba sumergible", cantidad=1, precio_unitario=59500),
                ItemDetalle(nombre="Cable sumergible 3x6mm", cantidad=10, precio_unitario=4760),
            ],
        )
        dte = construir_boleta(bol, caf=self.caf39, cert=self.cert)
        envio = construir_envio_boleta(
            [dte], rut_emisor="76111111-6", rut_envia="11111111-1", nro_resol=0, cert=self.cert
        )
        ok, errores = validar_contra_xsd(envio, XSD_BOLETA)
        self.assertTrue(ok, f"EnvioBOLETA 39 inválido contra XSD: {errores}")
        self.assertTrue(verificar_ted_xml(dte))
        self.assertTrue(verificar_firma_xmldsig(dte, "Documento"))
        self.assertTrue(verificar_firma_xmldsig(envio, "SetDTE"))

    # --- F1: boleta exenta (41) valida contra el XSD oficial y no lleva IVA ---
    def test_boleta_41_exenta_valida_xsd(self):
        bol = BoletaElectronica(
            tipo_dte=41,
            folio=3,
            fecha_emision="2026-12-04",
            emisor=self.emisor,
            items=[ItemDetalle(nombre="Servicio exento", cantidad=1, precio_unitario=50000)],
        )
        tot = bol.calcular_totales()
        self.assertEqual(tot["MntNeto"], 0)
        self.assertEqual(tot["IVA"], 0)
        self.assertEqual(tot["MntExe"], 50000)
        self.assertEqual(tot["MntTotal"], 50000)

        dte = construir_boleta(bol, caf=self.caf41, cert=self.cert)
        self.assertNotIn("<IVA>", dte)
        self.assertNotIn("<TasaIVA>", dte)
        envio = construir_envio_boleta(
            [dte], rut_emisor="76111111-6", rut_envia="11111111-1", cert=self.cert
        )
        ok, errores = validar_contra_xsd(envio, XSD_BOLETA)
        self.assertTrue(ok, f"EnvioBOLETA 41 inválido contra XSD: {errores}")
        self.assertTrue(verificar_ted_xml(dte))

    # --- F1: consumidor final por defecto (RUT 66666666-6) ---
    def test_consumidor_final_por_defecto(self):
        bol = BoletaElectronica(
            tipo_dte=39,
            folio=9,
            fecha_emision="2026-12-04",
            emisor=self.emisor,
            items=[ItemDetalle(nombre="Venta mostrador", cantidad=1, precio_unitario=2990)],
        )
        self.assertEqual(bol.receptor.rut, "66666666-6")
        dte = construir_boleta(bol, caf=self.caf39, cert=self.cert)
        self.assertIn("<RUTRecep>66666666-6</RUTRecep>", dte)
        envio = construir_envio_boleta([dte], rut_emisor="76111111-6", rut_envia="11111111-1", cert=self.cert)
        ok, errores = validar_contra_xsd(envio, XSD_BOLETA)
        self.assertTrue(ok, f"EnvioBOLETA consumidor final inválido: {errores}")

    # --- F1: receptor identificado ---
    def test_receptor_identificado_valida_xsd(self):
        bol = BoletaElectronica(
            tipo_dte=39,
            folio=11,
            fecha_emision="2026-12-04",
            emisor=self.emisor,
            receptor=ReceptorBoleta(
                rut="76.222.222-1",
                razon_social="CLIENTE IDENTIFICADO SPA",
                direccion="AV. SANTA MARIA 2450",
                comuna="SANTIAGO",
            ),
            items=[ItemDetalle(nombre="Servicio tecnico", cantidad=2, precio_unitario=23800)],
        )
        dte = construir_boleta(bol, caf=self.caf39, cert=self.cert)
        envio = construir_envio_boleta([dte], rut_emisor="76111111-6", rut_envia="11111111-1", cert=self.cert)
        ok, errores = validar_contra_xsd(envio, XSD_BOLETA)
        self.assertTrue(ok, f"EnvioBOLETA receptor identificado inválido: {errores}")
        self.assertIn("<RUTRecep>76222222-1</RUTRecep>", dte)

    # --- F1: sobre con boletas 39 y 41 (2 SubTotDTE) ---
    def test_envio_mixto_39_y_41(self):
        b39 = construir_boleta(
            BoletaElectronica(
                tipo_dte=39, folio=20, fecha_emision="2026-12-04", emisor=self.emisor,
                items=[ItemDetalle(nombre="Afecto", cantidad=1, precio_unitario=11900)],
            ),
            caf=self.caf39, cert=self.cert,
        )
        b41 = construir_boleta(
            BoletaElectronica(
                tipo_dte=41, folio=21, fecha_emision="2026-12-04", emisor=self.emisor,
                items=[ItemDetalle(nombre="Exento", cantidad=1, precio_unitario=5000)],
            ),
            caf=self.caf41, cert=self.cert,
        )
        envio = construir_envio_boleta(
            [b39, b41], rut_emisor="76111111-6", rut_envia="11111111-1", cert=self.cert
        )
        self.assertEqual(envio.count("<SubTotDTE>"), 2)
        ok, errores = validar_contra_xsd(envio, XSD_BOLETA)
        self.assertTrue(ok, f"EnvioBOLETA mixto inválido: {errores}")

    # --- F1: validaciones de modelo ---
    def test_rechaza_tipo_no_boleta(self):
        with self.assertRaises(ErrorValidacionDTE):
            BoletaElectronica(
                tipo_dte=33, folio=1, fecha_emision="2026-12-04", emisor=self.emisor,
                items=[ItemDetalle(nombre="X", cantidad=1, precio_unitario=1000)],
            )

    def test_rechaza_ind_servicio_invalido(self):
        with self.assertRaises(ErrorValidacionDTE):
            BoletaElectronica(
                tipo_dte=39, folio=1, fecha_emision="2026-12-04", emisor=self.emisor, ind_servicio=9,
                items=[ItemDetalle(nombre="X", cantidad=1, precio_unitario=1000)],
            )


if __name__ == "__main__":
    unittest.main()

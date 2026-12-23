"""Tests del scaffolding de certificación de boleta (F5), 100% offline.

Verifica que, dado un set `.txt` de boleta (39/41), el paquete de certificación (EnvioBOLETA + RVD) se
arme y valide contra los XSD oficiales SIN tocar el SII. El envío real a Maullín es el paso supervisado.
"""
from __future__ import annotations

import unittest

from dte_sii import (
    CertFirma,
    EmisorDTE,
    construir_boletas_set_pruebas,
    empaquetar_certificacion_boleta,
    validar_contra_xsd,
)
from dte_sii.caf import generar_caf_prueba

SET_BOLETA_TXT = """\
CASO 1
DOCUMENTO\tBOLETA ELECTRONICA
ITEM\tCANTIDAD\tPRECIO UNITARIO
Servicio de bombeo\t1\t11900

CASO 2
DOCUMENTO\tBOLETA ELECTRONICA
ITEM\tCANTIDAD\tPRECIO UNITARIO
Mantencion bomba\t2\t23800
Cable sumergible\t5\t4760

CASO 3
DOCUMENTO\tBOLETA EXENTA ELECTRONICA
ITEM\tCANTIDAD\tPRECIO UNITARIO
Servicio exento\t1\t50000
"""


class TestCertificacionBoleta(unittest.TestCase):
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

    def test_construir_boletas_del_set(self):
        boletas = construir_boletas_set_pruebas(
            SET_BOLETA_TXT, emisor=self.emisor, folios_iniciales={39: 1, 41: 1}
        )
        self.assertEqual(len(boletas), 3)
        self.assertEqual([b.tipo_dte for b in boletas], [39, 39, 41])
        # Folios correlativos por tipo
        self.assertEqual(boletas[0].folio, 1)
        self.assertEqual(boletas[1].folio, 2)
        self.assertEqual(boletas[2].folio, 1)
        self.assertEqual(boletas[0].ind_servicio, 3)
        # Segunda boleta: 2 ítems
        self.assertEqual(len(boletas[1].items), 2)

    def test_empaquetar_certificacion_omite_rvd_por_defecto_post_202208_y_valida_xsd(self):
        paquete_def = empaquetar_certificacion_boleta(
            SET_BOLETA_TXT,
            emisor=self.emisor,
            cafs_por_tipo={39: self.caf39, 41: self.caf41},
            cert=self.cert,
            rut_envia="11111111-1",
            fecha_emision="2026-12-04",
        )
        self.assertEqual(paquete_def["n_boletas"], 3)
        self.assertTrue(paquete_def["rvd_omitido"])
        self.assertIsNone(paquete_def["rvd_xml"])
        ok_env, err_env = validar_contra_xsd(paquete_def["envio_boleta_xml"], "EnvioBOLETA_v11.xsd")
        self.assertTrue(ok_env, f"EnvioBOLETA del set inválido: {err_env}")
        self.assertEqual(paquete_def["envio_boleta_xml"].count("<Documento "), 3)

        # Con incluir_rvd=True (o fecha histórica < 2022-08-01) sigue generando y validando ConsumoFolio_v10.xsd
        paquete_rvd = empaquetar_certificacion_boleta(
            SET_BOLETA_TXT,
            emisor=self.emisor,
            cafs_por_tipo={39: self.caf39, 41: self.caf41},
            cert=self.cert,
            rut_envia="11111111-1",
            fecha_emision="2026-12-04",
            incluir_rvd=True,
        )
        self.assertFalse(paquete_rvd["rvd_omitido"])
        self.assertIsNotNone(paquete_rvd["rvd_xml"])
        ok_rvd, err_rvd = validar_contra_xsd(paquete_rvd["rvd_xml"], "ConsumoFolio_v10.xsd")
        self.assertTrue(ok_rvd, f"RVD del set inválido: {err_rvd}")
        self.assertEqual(paquete_rvd["rvd_xml"].count("<Resumen>"), 2)

        paquete_hist = empaquetar_certificacion_boleta(
            SET_BOLETA_TXT,
            emisor=self.emisor,
            cafs_por_tipo={39: self.caf39, 41: self.caf41},
            cert=self.cert,
            rut_envia="11111111-1",
            fecha_emision="2022-07-31",
        )
        self.assertFalse(paquete_hist["rvd_omitido"])
        self.assertIsNotNone(paquete_hist["rvd_xml"])

    def test_set_boleta_real_sii_casos_1_a_5_valida_xsd(self):
        set_real = """\
SII SET DE PRUEBA DE BOLETA ELECTRONICA DE VENTAS Y SERVICIOS

CASO-1
==========

Item\t\t\t\t\tCantidad\tPrecio Unitario con IVA
Cambio de aceite\t\t\t1\t\t\t19900
Alineacion y balanceo \t\t\t1\t\t\t9900

CASO-2
=========

Item\t\t\t\t\tCantidad\tPrecio Unitario con IVA
Papel de regalo\t\t\t\t17\t\t\t120

CASO-3
=========

Item\t\t\t\t\tCantidad\tPrecio Unitario con IVA
Sandwic\t\t\t\t\t2\t\t\t1500
Bebida\t\t\t\t\t2\t\t\t550

CASO-4
=========

Item\t\t\t\t\tCantidad\tPrecio Unitario con IVA
item afecto 1\t\t\t\t8\t\t\t1590
item exento 2\t\t\t\t2\t\t\t1000

OBSERVACION: "El item 1 es un servicio afecto. El item 2 es un servicio exento."

CASO-5
=========

Item\t\t\t\t\tCantidad\tPrecio Unitario con IVA
Arroz\t\t\t\t\t5\t\t\t700

OBSERVACION: "Se debe informar en el XML Unidad de medida en Kg."

==========================================================================
OBSERVACIONES GENERALES
-----------------------
Debe referenciar el caso correspondiente a cada boleta en el XML. Ejemplo:
<CodRef> SET
<RazonRef> CASO-1
"""
        paquete = empaquetar_certificacion_boleta(
            set_real,
            emisor=self.emisor,
            cafs_por_tipo={39: self.caf39},
            cert=self.cert,
            rut_envia="11111111-1",
            fecha_emision="2026-12-16",
        )
        boletas = paquete["boletas"]
        envio_xml = paquete["envio_boleta_xml"]
        self.assertEqual(len(boletas), 5)
        self.assertTrue(paquete["rvd_omitido"])
        self.assertIsNone(paquete["rvd_xml"])
        self.assertEqual([b.folio for b in boletas], [1, 2, 3, 4, 5])
        self.assertEqual(boletas[2].items[0].nombre, "Sandwic")
        # CASO-4: afecto 12720 (Neto 10689 + IVA 2031) + exento 2000 = 14720
        tot4 = boletas[3].calcular_totales()
        self.assertEqual(tot4, {"MntNeto": 10689, "MntExe": 2000, "IVA": 2031, "MntTotal": 14720})
        self.assertIn("<IndExe>1</IndExe>", envio_xml)
        # CASO-5: Unidad de medida Kg
        self.assertEqual(boletas[4].items[0].unidad, "Kg")
        self.assertIn("<UnmdItem>Kg</UnmdItem>", envio_xml)
        # Referencias SET obligatorias en los 5 casos
        for n in range(1, 6):
            self.assertIn(f"<CodRef>SET</CodRef>\n<RazonRef>CASO-{n}</RazonRef>", envio_xml)
        ok_env, err_env = validar_contra_xsd(envio_xml, "EnvioBOLETA_v11.xsd")
        self.assertTrue(ok_env, f"EnvioBOLETA real inválido: {err_env}")


if __name__ == "__main__":
    unittest.main()

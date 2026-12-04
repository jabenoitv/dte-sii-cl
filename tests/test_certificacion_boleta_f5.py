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

    def test_empaquetar_certificacion_valida_xsd(self):
        paquete = empaquetar_certificacion_boleta(
            SET_BOLETA_TXT,
            emisor=self.emisor,
            cafs_por_tipo={39: self.caf39, 41: self.caf41},
            cert=self.cert,
            rut_envia="11111111-1",
            fecha_emision="2026-12-04",
        )
        self.assertEqual(paquete["n_boletas"], 3)
        # empaquetar ya valida ambos XSD internamente; revalidamos aquí para dejarlo explícito.
        ok_env, err_env = validar_contra_xsd(paquete["envio_boleta_xml"], "EnvioBOLETA_v11.xsd")
        self.assertTrue(ok_env, f"EnvioBOLETA del set inválido: {err_env}")
        ok_rvd, err_rvd = validar_contra_xsd(paquete["rvd_xml"], "ConsumoFolio_v10.xsd")
        self.assertTrue(ok_rvd, f"RVD del set inválido: {err_rvd}")
        # El EnvioBOLETA lleva las 3 boletas; el RVD resume 2 tipos (39 y 41)
        self.assertEqual(paquete["envio_boleta_xml"].count("<Documento "), 3)
        self.assertEqual(paquete["rvd_xml"].count("<Resumen>"), 2)


if __name__ == "__main__":
    unittest.main()

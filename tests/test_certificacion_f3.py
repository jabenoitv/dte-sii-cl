"""Pruebas de Fase F3: Parser y generador de Sets de Pruebas SII (Básico, Exento, Guía 52), Intercambio recibido y Simulación."""
from __future__ import annotations

import unittest

from dte_sii import (
    CertFirma,
    ChoferTransporte,
    DatosTransporte,
    EmisorDTE,
    ReceptorDTE,
    construir_dte,
    construir_envio_dte,
    construir_envio_set_pruebas,
    generar_documentos_simulacion,
    procesar_envio_intercambio_recibido,
    validar_contra_xsd,
    verificar_firma_xmldsig,
    verificar_ted_xml,
)
from dte_sii.caf import generar_caf_prueba

SET_BASICO_TXT = """
CASO  414175-1
==============

DOCUMENTO\tFACTURA ELECTRONICA

ITEM\t\t\tCANTIDAD\tPRECIO UNITARIO
Cajón AFECTO\t\t    123\t\t    923
Relleno AFECTO\t\t     53\t\t   1473


CASO  414175-2
==============
DOCUMENTO\tFACTURA ELECTRONICA

ITEM\t\t\tCANTIDAD\tPRECIO UNITARIO\t\tDESCUENTO ITEM
Pañuelo AFECTO\t\t    235\t\t   1926\t\t\t      4%
ITEM 2 AFECTO\t\t    161\t\t    990\t\t\t      5%


CASO  414175-3
==============
DOCUMENTO\tFACTURA ELECTRONICA

ITEM\t\t\tCANTIDAD\tPRECIO UNITARIO
Pintura B&W AFECTO\t     24\t\t   1937
ITEM 2 AFECTO\t\t    149\t\t   2975
ITEM 3 SERVICIO EXENTO\t      1\t\t  34705


CASO  414175-4
==============
DOCUMENTO\tFACTURA ELECTRONICA

ITEM\t\t\tCANTIDAD\tPRECIO UNITARIO
ITEM 1 AFECTO\t\t     81\t\t   1672
ITEM 2 AFECTO\t\t     35\t\t   1405
ITEM 3 SERVICIO EXENTO\t      2\t\t   6767

DESCUENTO GLOBAL ITEMES AFECTOS\t\t      6%


CASO  414175-5
==============
DOCUMENTO\t\tNOTA DE CREDITO ELECTRONICA
REFERENCIA\t\tFACTURA ELECTRONICA CORRESPONDIENTE A CASO  414175-1
RAZON REFERENCIA\tCORRIGE GIRO DEL RECEPTOR


CASO  414175-6
==============
DOCUMENTO\t\tNOTA DE CREDITO ELECTRONICA
REFERENCIA\t\tFACTURA  ELECTRONICA CORRESPONDIENTE A CASO  414175-2
RAZON REFERENCIA\tDEVOLUCION DE MERCADERIAS

ITEM\t\t\tCANTIDAD
Pañuelo AFECTO\t\t     86
ITEM 2 AFECTO\t\t    109


CASO  414175-7
==============
DOCUMENTO\t\tNOTA DE CREDITO ELECTRONICA
REFERENCIA\t\tFACTURA ELECTRONICA CORRESPONDIENTE A CASO  414175-3
RAZON REFERENCIA\tANULA FACTURA


CASO  414175-8
==============
DOCUMENTO\t\tNOTA DE DEBITO ELECTRONICA
REFERENCIA\t\tNOTA DE CREDITO ELECTRONICA CORRESPONDIENTE A CASO  414175-5
RAZON REFERENCIA\tANULA NOTA DE CREDITO ELECTRONICA
"""

SET_EXENTO_TXT = """
CASO  414178-1
==============
DOCUMENTO\tFACTURA NO AFECTA O EXENTA ELECTRONICA

ITEM\t\t\tCANTIDAD\tUNIDAD MEDIDA\tVALOR UNITARIO
HORAS PROGRAMADOR\t     12\t\tHora\t\t   6991


CASO  414178-2
==============
DOCUMENTO\t\tNOTA DE CREDITO ELECTRONICA
REFERENCIA\t\tFACTURA NO AFECTA O EXENTA ELECTRONICA CORRESPONDIENTE A CASO  414178-1
RAZON REFERENCIA\tMODIFICA MONTO

ITEM\t\t\tVALOR UNITARIO
HORAS PROGRAMADOR\t    874


CASO  414178-3
==============
DOCUMENTO\tFACTURA NO AFECTA O EXENTA ELECTRONICA

ITEM\t\t\t\t\tCANTIDAD\tVALOR UNITARIO
SERV CONSULTORIA FACT ELECTRONICA\t1\t\t 360368
SERV CONSULTORIA GUIA DESPACHO ELECT\t1\t\t 262001


CASO  414178-4
==============
DOCUMENTO\t\tNOTA DE CREDITO ELECTRONICA
REFERENCIA\t\tFACTURA NO AFECTA O EXENTA ELECTRONICA CORRESPONDIENTE A CASO  414178-3
RAZON REFERENCIA\tCORRIGE GIRO


CASO  414178-5
==============
DOCUMENTO\t\tNOTA DE DEBITO ELECTRONICA
REFERENCIA\t\tNOTA DE CREDITO ELECTRONICA CORRESPONDIENTE A CASO  414178-4
RAZON REFERENCIA\tANULA NOTA DE CREDITO ELECTRONICA
"""

SET_GUIA_52_TXT = """
CASO  428551-1
==============
DOCUMENTO\tGUIA DE DESPACHO
MOTIVO:\t\tTRASLADO DE MATERIALES ENTRE BODEGAS DE LA EMPRESA

ITEM\t\tCANTIDAD
ITEM 1\t\t     66
ITEM 2\t\t     87
ITEM 3\t\t     52


CASO  428551-2
==============
DOCUMENTO\tGUIA DE DESPACHO
MOTIVO:\t\tVENTA
TRASLADO POR: \tEMISOR DEL DOCUMENTO AL LOCAL DEL CLIENTE

ITEM\t\tCANTIDAD\tPRECIO UNITARIO
ITEM 1\t\t    202\t\t   4416
ITEM 2\t\t    383\t\t   1263


CASO  428551-3
==============
DOCUMENTO\tGUIA DE DESPACHO
MOTIVO:\t\tVENTA
TRASLADO POR: \tCLIENTE

ITEM\t\tCANTIDAD\tPRECIO UNITARIO
ITEM 1\t\t    124\t\t   1506
ITEM 2\t\t    248\t\t   3481
"""


class TestCertificacionFase3(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cert = CertFirma.generar_autofirmado_prueba(rut_firmante="11111111-1")
        cls.emisor = EmisorDTE(
            rut="76.111.111-6",
            razon_social="EMPRESA DEMO SPA",
            giro="PROGRAMACION INFORMATICA Y MONTAJES INDUSTRIALES",
            actecos=[620100, 631100],
            direccion_origen="AV. EJEMPLO 100",
            comuna_origen="RANCAGUA",
            ciudad_origen="RANCAGUA",
        )
        cls.cafs = {
            td: generar_caf_prueba(rut_emisor=cls.emisor.rut, tipo_dte=td, folio_desde=1, folio_hasta=100)[1]
            for td in (33, 34, 52, 56, 61)
        }

    def test_set_pruebas_basico_8_casos_valida_xsd_firmas_y_montos(self):
        docs, dtes_xml, envio_xml = construir_envio_set_pruebas(
            contenido_txt=SET_BASICO_TXT,
            emisor=self.emisor,
            cafs_por_tipo=self.cafs,
            cert=self.cert,
            rut_envia="11.111.111-1",
            fecha_emision="2026-11-18",
        )
        self.assertEqual(len(docs), 8)
        ok_xsd, errores = validar_contra_xsd(envio_xml, "EnvioDTE_v10.xsd")
        self.assertTrue(ok_xsd, f"Errores XSD en Set Básico: {errores}")
        self.assertTrue(verificar_firma_xmldsig(envio_xml, "SetDTE"))
        for x in dtes_xml:
            self.assertTrue(verificar_ted_xml(x))
            self.assertTrue(verificar_firma_xmldsig(x, "Documento"))

        # Verificar que CASO 5 (CORRIGE GIRO) y CASO 8 (ANULA NC de CORRIGE GIRO) tengan MntTotal=0
        self.assertEqual(docs[4].calcular_totales()["MntTotal"], 0)
        self.assertEqual(docs[7].calcular_totales()["MntTotal"], 0)
        # Verificar que CASO 7 (ANULA FACTURA CASO 3) tenga exactamente el mismo MntTotal que CASO 3
        self.assertEqual(docs[6].calcular_totales()["MntTotal"], docs[2].calcular_totales()["MntTotal"])

    def test_set_pruebas_factura_exenta_y_guia_despacho_52_validan_xsd(self):
        _, _, envio_exento = construir_envio_set_pruebas(
            contenido_txt=SET_EXENTO_TXT,
            emisor=self.emisor,
            cafs_por_tipo=self.cafs,
            cert=self.cert,
            rut_envia="11.111.111-1",
            fecha_emision="2026-11-18",
        )
        ok_ex, err_ex = validar_contra_xsd(envio_exento, "EnvioDTE_v10.xsd")
        self.assertTrue(ok_ex, f"Errores XSD en Set Exento: {err_ex}")

        transporte = DatosTransporte(
            patente="ABCD12",
            patente_carro="CR9988",
            rut_transportista=self.emisor.rut,
            chofer=ChoferTransporte(rut_chofer="11.111.111-1", nombre_chofer="CARLOS SOTO"),
            direccion_destino="TEATINOS 120",
            comuna_destino="SANTIAGO",
            ciudad_destino="SANTIAGO",
            fecha_salida="2026-11-18",
            hora_salida="09:00:00",
            fecha_llegada="2026-11-18",
        )
        docs_52, _, envio_52 = construir_envio_set_pruebas(
            contenido_txt=SET_GUIA_52_TXT,
            emisor=self.emisor,
            cafs_por_tipo=self.cafs,
            cert=self.cert,
            rut_envia="11.111.111-1",
            fecha_emision="2026-11-18",
            transporte_guia=transporte,
        )
        self.assertEqual([d.ind_traslado for d in docs_52], [5, 1, 1])
        self.assertEqual([d.tipo_despacho for d in docs_52], [None, 2, 1])
        ok_52, err_52 = validar_contra_xsd(envio_52, "EnvioDTE_v10.xsd")
        self.assertTrue(ok_52, f"Errores XSD en Set Guía 52: {err_52}")

    def test_etapa_intercambio_recibido_genera_3_xmls_validos_xsd(self):
        # Construimos un EnvioDTE simulando el que nos envía el SII (88888888-8) en Etapa 3
        emisor_sii_intercambio = EmisorDTE(
            rut="88.888.888-8",
            razon_social="PROVEEDOR SII PRUEBA INTERCAMBIO",
            giro="SERVICIOS INFORMATICOS",
            actecos=[620100],
            direccion_origen="TEATINOS 120",
            comuna_origen="SANTIAGO",
            ciudad_origen="SANTIAGO",
        )
        receptor_jbv = ReceptorDTE(
            rut=self.emisor.rut,
            razon_social=self.emisor.razon_social,
            giro=self.emisor.giro[:40],
            direccion=self.emisor.direccion_origen,
            comuna=self.emisor.comuna_origen,
            ciudad=self.emisor.ciudad_origen,
        )
        docs_sim = generar_documentos_simulacion(
            emisor=emisor_sii_intercambio,
            folios_iniciales={33: 50, 61: 20, 56: 10},
            receptor=receptor_jbv,
            fecha_emision="2026-11-18",
        )[:2]
        caf33_prov = generar_caf_prueba(rut_emisor=emisor_sii_intercambio.rut, tipo_dte=33, folio_desde=1, folio_hasta=100)[1]
        dtes_prov = [construir_dte(d, caf33_prov, cert=self.cert) for d in docs_sim]
        envio_entrante = construir_envio_dte(
            dtes_prov,
            rut_emisor=emisor_sii_intercambio.rut,
            rut_envia="11111111-1",
            rut_receptor=self.emisor.rut,
            cert=self.cert,
        )

        respuestas = procesar_envio_intercambio_recibido(
            envio_dte_recibido_xml=envio_entrante,
            rut_receptor_esperado=self.emisor.rut,
            rut_firmante="11.111.111-1",
            cert=self.cert,
        )
        ok_rec, err_rec = validar_contra_xsd(respuestas["RecepcionDTE"], "RespuestaEnvioDTE_v10.xsd")
        self.assertTrue(ok_rec, f"Errores XSD en RecepcionDTE: {err_rec}")
        ok_res, err_res = validar_contra_xsd(respuestas["ResultadoDTE"], "RespuestaEnvioDTE_v10.xsd")
        self.assertTrue(ok_res, f"Errores XSD en ResultadoDTE: {err_res}")
        ok_mer, err_mer = validar_contra_xsd(respuestas["EnvioRecibos"], "EnvioRecibos_v10.xsd")
        self.assertTrue(ok_mer, f"Errores XSD en EnvioRecibos: {err_mer}")

    def test_etapa_simulacion_10_documentos_validan_xsd(self):
        docs_sim = generar_documentos_simulacion(
            emisor=self.emisor,
            folios_iniciales={33: 50, 61: 20, 56: 10},
            fecha_emision="2026-11-18",
        )
        self.assertEqual(len(docs_sim), 10)
        dtes_xml = [construir_dte(d, self.cafs[d.tipo_dte], cert=self.cert) for d in docs_sim]
        envio_sim = construir_envio_dte(
            dtes_xml,
            rut_emisor=self.emisor.rut,
            rut_envia="11111111-1",
            cert=self.cert,
        )
        ok_sim, err_sim = validar_contra_xsd(envio_sim, "EnvioDTE_v10.xsd")
        self.assertTrue(ok_sim, f"Errores XSD en Set de Simulación: {err_sim}")


if __name__ == "__main__":
    unittest.main()

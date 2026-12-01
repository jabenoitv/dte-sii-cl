"""Pruebas de Fase F2: Conexión Maullín SII, interruptor de ambiente, Upload/Estado/Reclamo y XMLs de Intercambio."""
from __future__ import annotations

import html
import os
import unittest
from unittest import mock

from dte_sii import (
    CertFirma,
    ClienteSII,
    DetalleRecepcionDTE,
    DocumentoDTE,
    EmisorDTE,
    ErrorAmbienteSII,
    ErrorClienteSII,
    ItemDetalle,
    RecepcionEnvioDTE,
    ReceptorDTE,
    ReciboMercaderiaDTE,
    ResultadoComercialDTE,
    construir_dte,
    construir_envio_dte,
    construir_envio_recibos,
    construir_get_token_firmado,
    construir_respuesta_envio,
    validar_contra_xsd,
    verificar_firma_xmldsig,
)
from dte_sii.caf import generar_caf_prueba


class TestFase2MaullinEIntercambio(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cert = CertFirma.generar_autofirmado_prueba(rut_firmante="11111111-1")
        cls.emisor = EmisorDTE(
            rut="76.111.111-6",
            razon_social="EMPRESA DEMO SPA",
            giro="PROGRAMACION INFORMATICA Y MONTAJES",
            actecos=[620100],
            direccion_origen="AV. EJEMPLO 100",
            comuna_origen="RANCAGUA",
            ciudad_origen="RANCAGUA",
        )
        cls.receptor = ReceptorDTE(
            rut="76.222.222-1",
            razon_social="EMPRESA RECEPTORA DEMO S.A.",
            giro="BOMBAS HIDRAULICAS",
            direccion="AV. SANTA MARIA 2450",
            comuna="SANTIAGO",
            ciudad="SANTIAGO",
        )

    def test_interruptor_duro_ambiente_y_bloqueo_caf_certificacion_en_produccion(self):
        # 1. Por defecto siempre es certificacion (maullin.sii.cl)
        cli = ClienteSII(cert=self.cert, min_intervalo_seg=0)
        self.assertEqual(cli.ambiente, "certificacion")
        self.assertEqual(cli.servidor, "maullin.sii.cl")

        # 2. Intentar produccion sin SII_HABILITAR_PRODUCCION="SI_PRODUCCION" falla ruidosamente
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("SII_HABILITAR_PRODUCCION", None)
            with self.assertRaises(ErrorAmbienteSII):
                ClienteSII(ambiente="produccion", cert=self.cert, min_intervalo_seg=0)

        # 3. Aun con SII_HABILITAR_PRODUCCION="SI_PRODUCCION", enviar un DTE con CAF de certificacion (<IDK>100</IDK>) se bloquea
        _, caf_cert = generar_caf_prueba(rut_emisor=self.emisor.rut, tipo_dte=33, folio_desde=1, folio_hasta=10)
        doc = DocumentoDTE(
            tipo_dte=33,
            folio=1,
            fecha_emision="2026-11-18",
            emisor=self.emisor,
            receptor=self.receptor,
            items=[ItemDetalle(nombre="Prueba bloqueo CAF", cantidad=1, precio_unitario=10000)],
        )
        dte_xml = construir_dte(doc, caf_cert, cert=self.cert)
        envio_xml = construir_envio_dte([dte_xml], rut_emisor=self.emisor.rut, rut_envia="11111111-1", cert=self.cert)

        with mock.patch.dict(os.environ, {"SII_HABILITAR_PRODUCCION": "SI_PRODUCCION"}):
            cli_prod = ClienteSII(ambiente="produccion", cert=self.cert, min_intervalo_seg=0)
            with self.assertRaises(ErrorAmbienteSII):
                cli_prod.enviar_envio_dte("11111111-1", self.emisor.rut, envio_xml, token="TOKEN_FALSO")

    def test_semilla_en_vivo_maullin_y_firma_get_token(self):
        cli = ClienteSII(ambiente="certificacion", cert=self.cert, min_intervalo_seg=0)
        semilla = cli.obtener_semilla()
        self.assertTrue(semilla.isdigit() and len(semilla) >= 8, f"Semilla inesperada de Maullín: {semilla}")

        xml_get_token = construir_get_token_firmado(semilla, self.cert)
        self.assertIn(f"<Semilla>{semilla}</Semilla>", xml_get_token)
        self.assertIn("<SignatureValue>", xml_get_token)
        self.assertIn("<X509Certificate>", xml_get_token)

    def test_flujo_completo_token_cache_upload_estado_y_reclamo_simulado(self):
        llamadas: list[tuple[str, bytes, dict[str, str]]] = []

        def transporte_falso(url: str, data: bytes, headers: dict[str, str], timeout: int) -> bytes:
            llamadas.append((url, data, headers))
            if url.endswith("/CrSeed.jws"):
                inner = (
                    '<?xml version="1.0" encoding="UTF-8"?>'
                    '<SII:RESPUESTA xmlns:SII="http://www.sii.cl/XMLSchema">'
                    "<SII:RESP_HDR><ESTADO>00</ESTADO></SII:RESP_HDR>"
                    "<SII:RESP_BODY><SEMILLA>000012345678</SEMILLA></SII:RESP_BODY>"
                    "</SII:RESPUESTA>"
                )
                return (
                    '<soapenv:Envelope xmlns:soapenv="http://schemas.xmlsoap.org/soap/envelope/">'
                    f"<soapenv:Body><getSeedResponse><getSeedReturn>{html.escape(inner)}</getSeedReturn></getSeedResponse></soapenv:Body>"
                    "</soapenv:Envelope>"
                ).encode("utf-8")
            if url.endswith("/GetTokenFromSeed.jws"):
                inner = (
                    '<?xml version="1.0" encoding="UTF-8"?>'
                    '<SII:RESPUESTA xmlns:SII="http://www.sii.cl/XMLSchema">'
                    "<SII:RESP_HDR><ESTADO>00</ESTADO><GLOSA>Token Creado</GLOSA></SII:RESP_HDR>"
                    "<SII:RESP_BODY><TOKEN>TK_MAULLIN_998877</TOKEN></SII:RESP_BODY>"
                    "</SII:RESPUESTA>"
                )
                return (
                    '<soapenv:Envelope xmlns:soapenv="http://schemas.xmlsoap.org/soap/envelope/">'
                    f"<soapenv:Body><getTokenResponse><getTokenReturn>{html.escape(inner)}</getTokenReturn></getTokenResponse></soapenv:Body>"
                    "</soapenv:Envelope>"
                ).encode("utf-8")
            if url.endswith("/cgi_dte/UPL/DTEUpload"):
                return (
                    '<?xml version="1.0" encoding="ISO-8859-1"?>'
                    "<RECEPCIONDTE>"
                    "<RUTSENDER>11111111-1</RUTSENDER>"
                    "<RUTCOMPANY>76111111-6</RUTCOMPANY>"
                    "<FILE>envio_dte.xml</FILE>"
                    "<TIMESTAMP>2026-11-18 11:15:00</TIMESTAMP>"
                    "<STATUS>0</STATUS>"
                    "<TRACKID>2026111899</TRACKID>"
                    "</RECEPCIONDTE>"
                ).encode("iso-8859-1")
            if url.endswith("/QueryEstUp.jws"):
                inner = (
                    '<?xml version="1.0" encoding="UTF-8"?>'
                    '<SII:RESPUESTA xmlns:SII="http://www.sii.cl/XMLSchema">'
                    "<SII:RESP_HDR>"
                    "<TRACKID>2026111899</TRACKID>"
                    "<ESTADO>EPR</ESTADO>"
                    "<GLOSA>Envio Procesado</GLOSA>"
                    "<ACEPTADOS>1</ACEPTADOS>"
                    "<INFORMADOS>1</INFORMADOS>"
                    "<RECHAZADOS>0</RECHAZADOS>"
                    "<REPAROS>0</REPAROS>"
                    "</SII:RESP_HDR>"
                    "</SII:RESPUESTA>"
                )
                return (
                    '<soapenv:Envelope xmlns:soapenv="http://schemas.xmlsoap.org/soap/envelope/">'
                    f"<soapenv:Body><getEstUpResponse><getEstUpReturn>{html.escape(inner)}</getEstUpReturn></getEstUpResponse></soapenv:Body>"
                    "</soapenv:Envelope>"
                ).encode("utf-8")
            if url.endswith("/QueryEstDte.jws"):
                inner = (
                    '<?xml version="1.0" encoding="UTF-8"?>'
                    '<SII:RESPUESTA xmlns:SII="http://www.sii.cl/XMLSchema">'
                    "<SII:RESP_HDR>"
                    "<ESTADO>DOK</ESTADO>"
                    "<GLOSA>Documento Recibido por el SII. Datos Coinciden con los Registrados</GLOSA>"
                    "<ERR_CODE>0</ERR_CODE>"
                    "<NUM_ATENCION>554433</NUM_ATENCION>"
                    "</SII:RESP_HDR>"
                    "</SII:RESPUESTA>"
                )
                return (
                    '<soapenv:Envelope xmlns:soapenv="http://schemas.xmlsoap.org/soap/envelope/">'
                    f"<soapenv:Body><getEstDteResponse><getEstDteReturn>{html.escape(inner)}</getEstDteReturn></getEstDteResponse></soapenv:Body>"
                    "</soapenv:Envelope>"
                ).encode("utf-8")
            if "registroreclamodteservice" in url:
                return (
                    '<soapenv:Envelope xmlns:soapenv="http://schemas.xmlsoap.org/soap/envelope/">'
                    "<soapenv:Body><ns0:ingresarAceptacionReclamoDocResponse xmlns:ns0=\"http://ws.registroreclamodte.diii.sdi.sii.cl\">"
                    "<return><codResp>0</codResp><descResp>Accion Completada OK</descResp></return>"
                    "</ns0:ingresarAceptacionReclamoDocResponse></soapenv:Body></soapenv:Envelope>"
                ).encode("utf-8")
            raise AssertionError(f"URL no esperada: {url}")

        cli = ClienteSII(ambiente="certificacion", cert=self.cert, min_intervalo_seg=0, transporte_http=transporte_falso)
        tk1 = cli.obtener_token()
        tk2 = cli.obtener_token()  # Debe salir del caché sin volver a llamar CrSeed/GetTokenFromSeed
        self.assertEqual(tk1, "TK_MAULLIN_998877")
        self.assertEqual(tk1, tk2)
        self.assertEqual(len(llamadas), 2)  # Solo 1 CrSeed + 1 GetTokenFromSeed

        up = cli.enviar_envio_dte("11.111.111-1", self.emisor.rut, "<EnvioDTE/>")
        self.assertTrue(up.ok)
        self.assertEqual(up.track_id, "2026111899")
        self.assertIn(b'name="rutSender"\r\n\r\n11111111', llamadas[-1][1])
        self.assertIn(b'name="rutCompany"\r\n\r\n76111111', llamadas[-1][1])
        self.assertEqual(llamadas[-1][2]["Cookie"], "TOKEN=TK_MAULLIN_998877")

        est_up = cli.consultar_estado_envio(self.emisor.rut, up.track_id)
        self.assertTrue(est_up.ok)
        self.assertEqual(est_up.aceptados, 1)

        est_dte = cli.consultar_estado_dte(
            rut_consultante="11.111.111-1",
            rut_compania=self.emisor.rut,
            rut_receptor=self.receptor.rut,
            tipo_dte=33,
            folio=10,
            fecha_emision="2026-11-18",
            monto_total=297500,
        )
        self.assertTrue(est_dte.ok)
        self.assertIn(b"<FechaEmisionDte xsi:type=\"xsd:string\">18112026</FechaEmisionDte>", llamadas[-1][1])

        rec = cli.registrar_aceptacion_reclamo("76.222.222-1", 33, 7765, "ACD")
        self.assertEqual(rec["codResp"], 0)
        with self.assertRaises(ErrorClienteSII):
            cli.registrar_aceptacion_reclamo("76.222.222-1", 52, 100, "ACD")

    def test_intercambio_respuesta_dte_y_envio_recibos_validan_xsd_y_firma(self):
        # 1. RespuestaDTE modalidad RecepcionEnvio
        xml_recep = construir_respuesta_envio(
            rut_responde=self.receptor.rut,
            rut_recibe=self.emisor.rut,
            id_respuesta=1,
            nombre_contacto="Paulina Fuentes",
            mail_contacto="facturacion@ejemplo.cl",
            recepciones_envio=[
                RecepcionEnvioDTE(
                    nombre_archivo="F10T33.xml",
                    fecha_recepcion="2026-11-18T11:20:00",
                    cod_envio=101,
                    envio_dte_id="SetDoc",
                    rut_emisor=self.emisor.rut,
                    rut_receptor=self.receptor.rut,
                    estado_recep_env=0,
                    glosa="Envio Recibido Conforme",
                    recepciones_dte=[
                        DetalleRecepcionDTE(
                            tipo_dte=33,
                            folio=10,
                            fecha_emision="2026-11-18",
                            rut_emisor=self.emisor.rut,
                            rut_receptor=self.receptor.rut,
                            monto_total=297500,
                            estado_recep_dte=0,
                            glosa="DTE Recibido OK",
                        )
                    ],
                )
            ],
            cert=self.cert,
        )
        ok1, err1 = validar_contra_xsd(xml_recep, "RespuestaEnvioDTE_v10.xsd")
        self.assertTrue(ok1, f"Errores XSD en RespuestaDTE (RecepcionEnvio): {err1}")
        self.assertTrue(verificar_firma_xmldsig(xml_recep, "Resultado"))

        # 2. RespuestaDTE modalidad ResultadoDTE (aprobación comercial)
        xml_res = construir_respuesta_envio(
            rut_responde=self.receptor.rut,
            rut_recibe=self.emisor.rut,
            id_respuesta=2,
            resultados_dte=[
                ResultadoComercialDTE(
                    tipo_dte=33,
                    folio=10,
                    fecha_emision="2026-11-18",
                    rut_emisor=self.emisor.rut,
                    rut_receptor=self.receptor.rut,
                    monto_total=297500,
                    cod_envio=101,
                    estado_dte=0,
                    glosa="DTE Aceptado OK",
                )
            ],
            cert=self.cert,
        )
        ok2, err2 = validar_contra_xsd(xml_res, "RespuestaEnvioDTE_v10.xsd")
        self.assertTrue(ok2, f"Errores XSD en RespuestaDTE (ResultadoDTE): {err2}")
        self.assertTrue(verificar_firma_xmldsig(xml_res, "Resultado"))

        # 3. EnvioRecibos (Ley 19.983)
        xml_recibos = construir_envio_recibos(
            rut_responde=self.receptor.rut,
            rut_recibe=self.emisor.rut,
            nombre_contacto="Paulina Fuentes",
            mail_contacto="facturacion@ejemplo.cl",
            recibos=[
                ReciboMercaderiaDTE(
                    tipo_doc=33,
                    folio=10,
                    fecha_emision="2026-11-18",
                    rut_emisor=self.emisor.rut,
                    rut_receptor=self.receptor.rut,
                    monto_total=297500,
                    recinto="Casa Matriz Santiago",
                    rut_firma="11.111.111-1",
                )
            ],
            cert=self.cert,
        )
        ok3, err3 = validar_contra_xsd(xml_recibos, "EnvioRecibos_v10.xsd")
        self.assertTrue(ok3, f"Errores XSD en EnvioRecibos: {err3}")
        self.assertTrue(verificar_firma_xmldsig(xml_recibos, "SetRecibos"))


if __name__ == "__main__":
    unittest.main()

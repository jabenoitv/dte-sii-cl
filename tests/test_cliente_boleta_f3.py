"""Tests offline del cliente REST de envío de boleta (F3). Cero red: transporte HTTP inyectado / funciones puras.

No se contacta al SII. Se verifica que el request REST se arme exacto (URL por ambiente, Cookie TOKEN,
multipart con rutSender/dvSender/rutCompany/dvCompany/archivo), que el JSON de respuesta se parsee, y que
los interruptores de seguridad de producción (env var + bloqueo de CAF de pruebas) corten antes de la red.
"""
from __future__ import annotations

import os
import unittest

from dte_sii import (
    BoletaElectronica,
    CertFirma,
    ClienteBoletaREST,
    EmisorDTE,
    ErrorAmbienteSII,
    ItemDetalle,
    construir_boleta,
    construir_envio_boleta,
    construir_request_envio_boleta,
    parsear_respuesta_envio_boleta,
)
from dte_sii.caf import generar_caf_prueba


class _TransporteFalso:
    """Captura la última llamada HTTP y devuelve un JSON fijo, sin tocar la red."""

    def __init__(self, respuesta: bytes):
        self.respuesta = respuesta
        self.url = ""
        self.headers: dict[str, str] = {}
        self.body = b""

    def __call__(self, url: str, data: bytes, headers: dict[str, str], timeout: int = 30) -> bytes:
        self.url = url
        self.headers = dict(headers)
        self.body = data
        return self.respuesta


class TestClienteBoletaREST(unittest.TestCase):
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
        dte = construir_boleta(
            BoletaElectronica(
                tipo_dte=39, folio=1, fecha_emision="2026-12-04", emisor=cls.emisor,
                items=[ItemDetalle(nombre="Servicio", cantidad=1, precio_unitario=11900)],
            ),
            caf=cls.caf39, cert=cls.cert,
        )
        cls.envio = construir_envio_boleta([dte], rut_emisor="76111111-6", rut_envia="11111111-1", cert=cls.cert)

    # --- request REST armado correctamente, offline ---
    def test_request_certificacion_a_pangal(self):
        url, headers, body = construir_request_envio_boleta(
            ambiente="certificacion", rut_sender="11.111.111-1", rut_company="76.111.111-6",
            envio_xml=self.envio, token="TK-FALSO",
        )
        self.assertEqual(url, "https://pangal.sii.cl/recursos/v1/boleta.electronica.envio")
        self.assertEqual(headers["Cookie"], "TOKEN=TK-FALSO")
        self.assertIn("multipart/form-data", headers["Content-Type"])
        self.assertEqual(headers["Accept"], "application/json")
        for campo in (b'name="rutSender"', b'name="dvSender"', b'name="rutCompany"',
                      b'name="dvCompany"', b'name="archivo"'):
            self.assertIn(campo, body)
        self.assertIn(b"11111111", body)  # cuerpo del RUT sender
        self.assertIn(b"<EnvioBOLETA", body)

    def test_request_produccion_a_rahue(self):
        url, _, _ = construir_request_envio_boleta(
            ambiente="produccion", rut_sender="11.111.111-1", rut_company="76.111.111-6",
            envio_xml=self.envio, token="TK",
        )
        self.assertEqual(url, "https://rahue.sii.cl/recursos/v1/boleta.electronica.envio")

    # --- parseo del JSON de respuesta ---
    def test_parseo_respuesta_recibida(self):
        r = parsear_respuesta_envio_boleta(
            b'{"trackid": 987654321, "estado": "REC", "descripcion": "Envio recibido con exito"}'
        )
        self.assertEqual(r.track_id, "987654321")
        self.assertEqual(r.estado, "REC")
        self.assertTrue(r.ok)

    def test_parseo_respuesta_rechazada(self):
        r = parsear_respuesta_envio_boleta(b'{"estado": "ERR", "descripcion": "Token invalido"}')
        self.assertFalse(r.ok)
        self.assertEqual(r.glosa, "Token invalido")

    # --- envío con transporte inyectado (sin red) ---
    def test_envio_con_transporte_falso(self):
        transporte = _TransporteFalso(b'{"trackid": 123, "estado": "REC"}')
        cli = ClienteBoletaREST(ambiente="certificacion", transporte_http=transporte)
        resp = cli.enviar_envio_boleta(
            rut_sender="11.111.111-1", rut_company="76.111.111-6", envio_xml=self.envio, token="TK-FALSO",
        )
        self.assertTrue(resp.ok)
        self.assertEqual(resp.track_id, "123")
        self.assertEqual(transporte.url, "https://pangal.sii.cl/recursos/v1/boleta.electronica.envio")
        self.assertEqual(transporte.headers["Cookie"], "TOKEN=TK-FALSO")

    # --- interruptores de seguridad de producción ---
    def test_produccion_sin_env_var_rechazada(self):
        os.environ.pop("SII_HABILITAR_PRODUCCION", None)
        with self.assertRaises(ErrorAmbienteSII):
            ClienteBoletaREST(ambiente="produccion")

    def test_produccion_bloquea_caf_de_pruebas(self):
        os.environ["SII_HABILITAR_PRODUCCION"] = "SI_PRODUCCION"
        try:
            transporte = _TransporteFalso(b'{"trackid": 1, "estado": "REC"}')
            cli = ClienteBoletaREST(ambiente="produccion", transporte_http=transporte)
            # El sobre lleva CAF de pruebas (<IDK>100</IDK>): debe cortar ANTES de tocar la red.
            with self.assertRaises(ErrorAmbienteSII):
                cli.enviar_envio_boleta(
                    rut_sender="11.111.111-1", rut_company="76.111.111-6",
                    envio_xml=self.envio, token="TK",
                )
            self.assertEqual(transporte.url, "")  # nunca se envió
        finally:
            os.environ.pop("SII_HABILITAR_PRODUCCION", None)

    def test_flujo_auth_rest_apicert_semilla_token_y_envio(self):
        llamadas_get: list[str] = []
        llamadas_post: list[tuple[str, dict[str, str], bytes]] = []

        def fake_get(url: str, headers: dict[str, str], timeout: int = 30) -> bytes:
            llamadas_get.append(url)
            if url.endswith("/boleta.electronica.semilla"):
                return b'<SII:RESPUESTA xmlns:SII="http://www.sii.cl/XMLSchema"><SII:RESP_BODY><SEMILLA>123456789012</SEMILLA></SII:RESP_BODY><SII:RESP_HDR><ESTADO>00</ESTADO></SII:RESP_HDR></SII:RESPUESTA>'
            return b'{"estado": "EPR", "estadistica": [{"tipo": 39, "aceptados": 1}]}'

        def fake_post(url: str, data: bytes, headers: dict[str, str], timeout: int = 30) -> bytes:
            llamadas_post.append((url, dict(headers), data))
            if url.endswith("/boleta.electronica.token"):
                return b'<SII:RESPUESTA xmlns:SII="http://www.sii.cl/XMLSchema"><SII:RESP_BODY><TOKEN>TK-REST-BOLETA</TOKEN></SII:RESP_BODY><SII:RESP_HDR><ESTADO>00</ESTADO></SII:RESP_HDR></SII:RESPUESTA>'
            return b'{"trackid": "999888", "estado": "REC"}'

        cli = ClienteBoletaREST(
            ambiente="certificacion",
            cert=self.cert,
            transporte_http=fake_post,
            transporte_get=fake_get,
        )
        resp = cli.enviar_envio_boleta(
            rut_sender="11.111.111-1", rut_company="76.111.111-6", envio_xml=self.envio
        )
        est = cli.consultar_estado_envio("76.111.111-6", resp.track_id)

        self.assertTrue(resp.ok)
        self.assertEqual(resp.track_id, "999888")
        self.assertEqual(llamadas_get[0], "https://apicert.sii.cl/recursos/v1/boleta.electronica.semilla")
        self.assertEqual(llamadas_post[0][0], "https://apicert.sii.cl/recursos/v1/boleta.electronica.token")
        self.assertIn(b"<getToken>", llamadas_post[0][2])
        self.assertEqual(llamadas_post[1][0], "https://pangal.sii.cl/recursos/v1/boleta.electronica.envio")
        self.assertEqual(llamadas_post[1][1]["Cookie"], "TOKEN=TK-REST-BOLETA")
        self.assertEqual(llamadas_get[1], "https://apicert.sii.cl/recursos/v1/boleta.electronica.envio/76111111-6-999888")
        self.assertEqual(est["estado"], "EPR")


if __name__ == "__main__":
    unittest.main()

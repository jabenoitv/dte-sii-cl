"""Pruebas unitarias para conectores_chile (SII RCV sandbox/live y Mercado Público)."""
from __future__ import annotations

import json
import os
import unittest
from unittest.mock import MagicMock, patch

from conectores_chile.mercadopublico import ConectorMercadoPublico
from conectores_chile.sii import ConectorRCV, SesionSII, limpiar_rut


class _FakeCookie:
    def __init__(self, name: str, value: str):
        self.name = name
        self.value = value


class _FakeResponse:
    def __init__(self, status_code: int = 200, json_data: dict | None = None, text: str = ""):
        self.status_code = status_code
        self._json = json_data
        self.text = text or json.dumps(json_data or {})

    def json(self):
        return self._json


def _crear_cliente_sii_falso(cookies: list[_FakeCookie], handler):
    llamadas = []

    class _FakeCookies:
        def __init__(self):
            self.jar = list(cookies)

    class _FakeClient:
        def __init__(self, *args, **kwargs):
            self.cookies = _FakeCookies()

        def post(self, url, data=None, json=None):
            llamadas.append({"url": url, "data": data, "json": json})
            return handler(url, data=data, json=json)

        def close(self):
            pass

    return _FakeClient, llamadas


class TestConectoresChile(unittest.TestCase):
    def test_limpiar_rut(self):
        self.assertEqual(limpiar_rut("76.111.111-6"), ("76111111", "6"))
        self.assertEqual(limpiar_rut("60803000-k"), ("60803000", "K"))

    def test_rcv_sandbox_resumen_y_detalle(self):
        cli = ConectorRCV(sandbox=True)
        res = cli.obtener_resumen(rut="76.111.111-6", periodo="202611", operacion="COMPRA")
        self.assertIn("totales", res)
        self.assertIn("monto_exento", res["totales"])
        self.assertGreater(res["totales"]["total_documentos"], 0)
        det = cli.obtener_detalle(rut="76.111.111-6", periodo="202611", operacion="COMPRA")
        self.assertIn("documentos", det)
        self.assertGreater(len(det["documentos"]), 0)
        self.assertIn("semaforo_8dias", det["documentos"][0])
        self.assertIn("monto_exento", det["documentos"][0])

    def test_rcv_sin_sandbox_exige_clave(self):
        cli = ConectorRCV(sandbox=False)
        with self.assertRaises(ValueError):
            cli.obtener_resumen(rut="76.111.111-6", periodo="202611")
        with self.assertRaises(ValueError):
            cli.obtener_detalle(rut="76.111.111-6", periodo="202611")
        with self.assertRaises(ValueError):
            cli.obtener_periodo_completo(rut="76.111.111-6", periodo="202611")

    def test_sesion_sin_cookie_token_falla(self):
        fake_cls, _ = _crear_cliente_sii_falso(
            cookies=[_FakeCookie("RUT_NS", "76111111")],
            handler=lambda url, **kw: _FakeResponse(200, text="<html>ok</html>"),
        )
        with patch("conectores_chile.sii.rcv.httpx.Client", fake_cls):
            ses = SesionSII()
            with self.assertRaises(RuntimeError):
                ses.iniciar_sesion("76.111.111-6", "clave_demo")
            ses.cerrar()

    def test_rcv_token_conversation_id_det_y_monto_exento(self):
        def handler(url, data=None, json=None):
            if "CAutInicio" in url:
                return _FakeResponse(200, text="<html>ok</html>")
            ns = json["metaData"]["namespace"]
            if ns.endswith("getResumen"):
                return _FakeResponse(
                    200,
                    json_data={
                        "respEstado": {"codRespuesta": 0, "msgeRespuesta": None},
                        "data": [
                            {
                                "rsmnTipoDocInteger": 34,
                                "dcvNombreTipoDoc": "Factura no Afecta o Exenta Electrónica",
                                "dcvTipoIngresoDoc": "DET_ELE",
                                "rsmnMntExe": 25000,
                                "rsmnMntNeto": 0,
                                "rsmnMntIVA": 0,
                                "rsmnMntTotal": 25000,
                                "rsmnTotDoc": 1,
                            }
                        ],
                    },
                )
            return _FakeResponse(
                200,
                json_data={
                    "respEstado": {"codRespuesta": 0, "msgeRespuesta": None},
                    "data": [
                        {
                            "detTipoDoc": None,
                            "detRutDoc": 60910000,
                            "detDvDoc": "1",
                            "detRznSoc": "SERVICIO DEMO S.A.",
                            "detNroDoc": 445566,
                            "detFchDoc": "25/11/2026",
                            "detFecRecepcion": "26/11/2026 09:15:00",
                            "detMntExe": 25000,
                            "detMntNeto": 0,
                            "detMntIVA": 0,
                            "detMntTotal": 25000,
                            "detFecAcuse": None,
                            "detFecReclamado": None,
                        }
                    ],
                },
            )

        fake_cls, llamadas = _crear_cliente_sii_falso(
            cookies=[_FakeCookie("TOKEN", "tok_sii_demo_123"), _FakeCookie("RUT_NS", "76111111")],
            handler=handler,
        )
        with patch("conectores_chile.sii.rcv.httpx.Client", fake_cls):
            cli = ConectorRCV(sandbox=False)
            res = cli.obtener_resumen("76.111.111-6", clave="secret", periodo="202611", operacion="COMPRA")
            det = cli.obtener_detalle(
                "76.111.111-6",
                clave="secret",
                periodo="202611",
                operacion="COMPRA",
                cod_tipo_doc=34,
                estado_contab="PENDIENTE",
            )

        self.assertEqual(res["cod_respuesta"], 0)
        self.assertEqual(res["totales"]["monto_exento"], 25000)
        self.assertEqual(res["totales"]["monto_neto"], 0)
        self.assertEqual(res["por_tipo_documento"][0]["monto_exento"], 25000)
        self.assertEqual(res["por_tipo_documento"][0]["tipo_ingreso"], "DET_ELE")

        # Verifica que conversationId usa la cookie TOKEN (no "1")
        req_resumen = [c for c in llamadas if c["json"] and c["json"]["metaData"]["namespace"].endswith("getResumen")][0]
        req_detalle = [c for c in llamadas if c["json"] and c["json"]["metaData"]["namespace"].endswith("getDetalleCompra")][0]
        self.assertEqual(req_resumen["json"]["metaData"]["conversationId"], "tok_sii_demo_123")
        self.assertEqual(req_detalle["json"]["metaData"]["conversationId"], "tok_sii_demo_123")
        self.assertEqual(req_detalle["json"]["data"]["estadoContab"], "PENDIENTE")

        doc = det["documentos"][0]
        self.assertEqual(doc["folio"], 445566)
        self.assertEqual(doc["codigo_tipo_dte"], 34)
        self.assertEqual(doc["contraparte_rut"], "60910000-1")
        self.assertEqual(doc["contraparte_razon_social"], "SERVICIO DEMO S.A.")
        self.assertEqual(doc["fecha_emision"], "2026-11-25")
        self.assertEqual(doc["fecha_recepcion_sii"], "2026-11-26")
        self.assertEqual(doc["monto_exento"], 25000)
        self.assertEqual(doc["monto_neto"], 0)
        self.assertEqual(doc["monto_total"], 25000)

    def test_rcv_rechaza_cod_respuesta_99_y_acepta_3(self):
        cli = ConectorRCV(sandbox=False)
        with self.assertRaises(RuntimeError) as ctx:
            cli._normalizar_resumen_sii(
                {"respEstado": {"codRespuesta": 99, "msgeRespuesta": "Token expirado"}},
                "76111111",
                "6",
                "202611",
                "COMPRA",
            )
        self.assertIn("cod=99", str(ctx.exception))

        vacio = cli._normalizar_resumen_sii(
            {"respEstado": {"codRespuesta": 3, "msgeRespuesta": None}, "data": None},
            "76111111",
            "6",
            "202611",
            "VENTA",
        )
        self.assertEqual(vacio["cod_respuesta"], 3)
        self.assertEqual(vacio["totales"]["total_documentos"], 0)

    def test_rcv_tipo_48_y_obtener_periodo_completo(self):
        def handler(url, data=None, json=None):
            if "CAutInicio" in url:
                return _FakeResponse(200, text="<html>ok</html>")
            ns = json["metaData"]["namespace"]
            d = json["data"]
            if ns.endswith("getResumen"):
                if d["operacion"] == "COMPRA" and d["estadoContab"] == "REGISTRO":
                    return _FakeResponse(
                        200,
                        json_data={
                            "respEstado": {"codRespuesta": 0},
                            "data": [{"rsmnTipoDocInteger": 33, "rsmnTotDoc": 1, "rsmnMntExe": 0, "rsmnMntNeto": 10000, "rsmnMntIVA": 1900, "rsmnMntTotal": 11900}],
                        },
                    )
                if d["operacion"] == "COMPRA" and d["estadoContab"] == "PENDIENTE":
                    return _FakeResponse(
                        200,
                        json_data={"respEstado": {"codRespuesta": 3}, "data": []},
                    )
                return _FakeResponse(
                    200,
                    json_data={
                        "respEstado": {"codRespuesta": 0},
                        "data": [
                            {"rsmnTipoDocInteger": 39, "rsmnTotDoc": 2, "rsmnMntExe": 0, "rsmnMntNeto": 10000, "rsmnMntIVA": 1900, "rsmnMntTotal": 11900},
                            {"rsmnTipoDocInteger": 48, "rsmnTotDoc": 1, "rsmnMntExe": 0, "rsmnMntNeto": 50000, "rsmnMntIVA": 9500, "rsmnMntTotal": 59500},
                        ],
                    },
                )
            if ns.endswith("getDetalleCompra"):
                return _FakeResponse(
                    200,
                    json_data={
                        "respEstado": {"codRespuesta": 0},
                        "data": [
                            {
                                "detTipoDoc": 33,
                                "detRutDoc": 77111222,
                                "detDvDoc": "3",
                                "detRznSoc": "PROVEEDOR DEMO LTDA",
                                "detNroDoc": 101,
                                "detFchDoc": "10/11/2026",
                                "detFecRecepcion": "11/11/2026 12:00:00",
                                "detMntExe": 0,
                                "detMntNeto": 10000,
                                "detMntIVA": 1900,
                                "detMntTotal": 11900,
                                "detFecAcuse": "12/11/2026",
                            }
                        ],
                    },
                )
            if d["codTipoDoc"] == 48:
                return _FakeResponse(
                    200,
                    json_data={
                        "respEstado": {"codRespuesta": 0},
                        "data": [
                            {
                                "detTipoDoc": None,
                                "detRutDoc": None,
                                "detDvDoc": None,
                                "detRznSoc": None,
                                "detNroDoc": 202611,
                                "detFchDoc": "",
                                "detMntExe": 0,
                                "detMntNeto": 50000,
                                "detMntIVA": 9500,
                                "detMntTotal": 59500,
                            }
                        ],
                    },
                )
            return _FakeResponse(
                200,
                json_data={
                    "respEstado": {"codRespuesta": 0},
                    "data": [
                        {
                            "detTipoDoc": 39,
                            "detRutDoc": 66666666,
                            "detDvDoc": "6",
                            "detRznSoc": "CONSUMIDOR FINAL",
                            "detNroDoc": 55,
                            "detFchDoc": "15/11/2026",
                            "detMntExe": 0,
                            "detMntNeto": 10000,
                            "detMntIVA": 1900,
                            "detMntTotal": 11900,
                        }
                    ],
                },
            )

        fake_cls, llamadas = _crear_cliente_sii_falso(
            cookies=[_FakeCookie("TOKEN", "tok_periodo_999")],
            handler=handler,
        )
        with patch("conectores_chile.sii.rcv.httpx.Client", fake_cls):
            cli = ConectorRCV(sandbox=False)
            completo = cli.obtener_periodo_completo("76.111.111-6", clave="secret", periodo="202611")

        # Solo 1 login para las 3 operaciones (COMPRA REGISTRO/PENDIENTE + VENTA REGISTRO)
        logins = [c for c in llamadas if "CAutInicio" in c["url"]]
        self.assertEqual(len(logins), 1)
        self.assertEqual(completo["ambiente"], "PRODUCCION_SII")
        self.assertEqual(len(completo["compras_registro"]["documentos"]), 1)
        self.assertEqual(completo["compras_registro"]["documentos"][0]["estado_acuse"], "ACEPTADO")
        self.assertEqual(completo["compras_pendiente"]["resumen"]["cod_respuesta"], 3)
        self.assertEqual(completo["compras_pendiente"]["documentos"], [])

        ventas_docs = completo["ventas_registro"]["documentos"]
        self.assertEqual(len(ventas_docs), 2)
        doc48 = [x for x in ventas_docs if x["codigo_tipo_dte"] == 48][0]
        self.assertEqual(doc48["nombre_tipo_dte"], "Comprobante de Pago Electrónico")
        self.assertEqual(doc48["contraparte_rut"], "SII-RCV-48")
        self.assertEqual(doc48["contraparte_razon_social"], "Comprobantes Pago Electrónico (RCV SII)")
        self.assertEqual(doc48["fecha_emision"], "2026-11-30")
        self.assertEqual(doc48["monto_total"], 59500)

        sb = ConectorRCV(sandbox=True).obtener_periodo_completo("76.111.111-6", periodo="202611")
        self.assertEqual(sb["ambiente"], "SANDBOX_SIMULACION")
        self.assertGreater(len(sb["compras_registro"]["documentos"]), 0)
        self.assertGreater(len(sb["ventas_registro"]["documentos"]), 0)

    def test_mercadopublico_exige_ticket(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(ValueError):
                ConectorMercadoPublico()

    def test_mercadopublico_filtra_respuesta(self):
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "Cantidad": 2,
            "Listado": [
                {"CodigoExterno": "100-1-L126", "Nombre": "Servicio de climatización", "CodigoEstado": 5, "FechaCierre": "2026-12-10"},
                {"CodigoExterno": "200-2-L126", "Nombre": "Insumos de oficina", "CodigoEstado": 5, "FechaCierre": "2026-12-12"},
            ],
        }
        mock_client = MagicMock()
        mock_client.__enter__.return_value.get.return_value = mock_resp

        with patch("conectores_chile.mercadopublico.licitaciones.httpx.Client", return_value=mock_client):
            mp = ConectorMercadoPublico(ticket="DEMO-TICKET-SIN-SECRETO")
            out = mp.buscar_licitaciones_dia(fecha_ddmmyyyy="01122026", termino_filtro="climatización")
        self.assertEqual(out["cantidad_resultado"], 1)
        self.assertEqual(out["licitaciones"][0]["codigo_externo"], "100-1-L126")


if __name__ == "__main__":
    unittest.main()

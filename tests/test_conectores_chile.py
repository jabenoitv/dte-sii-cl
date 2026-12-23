"""Pruebas unitarias para conectores_chile (SII RCV sandbox/live y Mercado Público)."""
from __future__ import annotations

import json
import os
import unittest
from unittest.mock import MagicMock, patch

from conectores_chile.mercadopublico import ConectorMercadoPublico
from conectores_chile.sii import ConectorRCV, ConectorTributarioSII, SesionSII, limpiar_rut
from dte_sii.cliente_sii import ClienteSII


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

        def post(self, url, data=None, json=None, headers=None, **kwargs):
            llamadas.append({"url": url, "data": data, "json": json, "headers": headers})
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

    def test_tributario_sin_sandbox_exige_clave_y_sandbox_explicito(self):
        cli = ConectorTributarioSII(sandbox=False)
        with self.assertRaises(ValueError):
            cli.consultar_bhe_recibidas("76.111.111-6", anio=2026, mes=11)
        with self.assertRaises(ValueError):
            cli.consultar_estado_f29("76.111.111-6", anio=2026, mes=11)
        with self.assertRaises(ValueError):
            cli.consultar_propuesta_f29("76.111.111-6", anio=2026, mes=11)

        sb = ConectorTributarioSII(sandbox=True)
        bhe = sb.consultar_bhe_recibidas("76.111.111-6", anio=2026, mes=11)
        self.assertEqual(bhe["origen"], "SANDBOX")
        self.assertGreater(bhe["total_bruto"], 0)
        f29 = sb.consultar_estado_f29("76.111.111-6", anio=2026, mes=11)
        self.assertEqual(f29["origen"], "SANDBOX")
        self.assertFalse(f29["declarado"])
        prop = sb.consultar_propuesta_f29("76.111.111-6", anio=2026, mes=11)
        self.assertFalse(prop["disponible"])

    def test_tributario_bhe_recibidas_parsing_y_error(self):
        html_bhe = """
        <table border="1">
          <tr><td colspan="10">Contribuyente: EMPRESA DEMO SPA</td></tr>
          <tr><td colspan="4">Boleta</td><td colspan="3">Emisor</td><td colspan="3">Honorarios</td></tr>
          <tr><td>N°</td><td>Fecha</td><td>Estado</td><td>Fecha Anulación</td><td>Rut</td><td>Nombre</td><td>Soc. Prof.</td><td>Brutos</td><td>Retenido</td><td>Pagado</td></tr>
          <tr><td>42</td><td>15/11/2026</td><td>VIGENTE</td><td></td><td>11.111.111-1</td><td>ANA PEREZ DEMO</td><td>NO</td><td>100.000</td><td>15.250</td><td>84.750</td></tr>
          <tr><td>43</td><td>18/11/2026</td><td>ANULADA</td><td>19/11/2026</td><td>22.222.222-2</td><td>LUIS SOTO DEMO</td><td>NO</td><td>50.000</td><td>7.625</td><td>42.375</td></tr>
          <tr><td colspan="7">Totales* :</td><td>100.000</td><td>15.250</td><td>84.750</td></tr>
        </table>
        """

        def handler(url, data=None, json=None):
            if "CAutInicio" in url:
                return _FakeResponse(200, text="<html>ok</html>")
            return _FakeResponse(200, text=html_bhe)

        fake_cls, _ = _crear_cliente_sii_falso(cookies=[_FakeCookie("TOKEN", "tok_bhe_1")], handler=handler)
        with patch("conectores_chile.sii.rcv.httpx.Client", fake_cls):
            res = ConectorTributarioSII(sandbox=False).consultar_bhe_recibidas("76.111.111-6", clave="sec", anio=2026, mes=11)

        self.assertEqual(res["origen"], "SII")
        self.assertEqual(res["total_boletas"], 2)
        self.assertEqual(res["total_bruto"], 100000)
        self.assertEqual(res["total_retencion"], 15250)
        self.assertEqual(res["total_liquido"], 84750)
        self.assertEqual(res["boletas"][0]["fecha"], "2026-11-15")
        self.assertEqual(res["boletas"][0]["rut_emisor"], "11111111-1")
        self.assertEqual(res["boletas"][1]["estado"], "ANULADA")

        fake_err, _ = _crear_cliente_sii_falso(
            cookies=[_FakeCookie("TOKEN", "tok_bhe_1")],
            handler=lambda url, **kw: _FakeResponse(200, text="<html>ok</html>") if "CAutInicio" in url else _FakeResponse(500, text="fail"),
        )
        with patch("conectores_chile.sii.rcv.httpx.Client", fake_err):
            with self.assertRaises(RuntimeError):
                ConectorTributarioSII(sandbox=False).consultar_bhe_recibidas("76.111.111-6", clave="sec", anio=2026, mes=11)

    def test_tributario_estado_f29_y_propuesta(self):
        def handler_declarado(url, data=None, json=None):
            if "CAutInicio" in url:
                return _FakeResponse(200, text="<html>ok</html>")
            if "getDeclaracionConEstados" in url:
                return _FakeResponse(
                    200,
                    json_data={
                        "data": [
                            {
                                "estadoDeclaracionId": 1,
                                "enNegocio": True,
                                "folio": "987654321",
                                "fechaPresentacion": "2026-12-12",
                                "montoPagado": 125000,
                                "estadoDeclaracionDesc": "VIGENTE",
                            }
                        ],
                        "metaData": {"errors": None},
                    },
                )
            return _FakeResponse(
                200,
                json_data={
                    "data": {
                        "tipopropuesta": 40,
                        "listCodPropuestos": [{"codigo": "563", "valor": "100000"}, {"codigo": "115", "valor": "1"}],
                        "listCodAdministrativos": [],
                    },
                    "metaData": {"errors": None},
                },
            )

        fake_cls, _ = _crear_cliente_sii_falso(cookies=[_FakeCookie("TOKEN", "tok_f29")], handler=handler_declarado)
        with patch("conectores_chile.sii.rcv.httpx.Client", fake_cls):
            con = ConectorTributarioSII(sandbox=False)
            est = con.consultar_estado_f29("76.111.111-6", clave="sec", anio=2026, mes=11)
            prop = con.consultar_propuesta_f29("76.111.111-6", clave="sec", anio=2026, mes=11)

        self.assertTrue(est["declarado"])
        self.assertEqual(est["folio"], "987654321")
        self.assertEqual(est["monto_pagado"], 125000)
        self.assertEqual(est["estado_sii"], "VIGENTE")
        self.assertEqual(est["origen"], "SII")
        self.assertTrue(prop["disponible"])
        self.assertEqual(prop["codigos"]["563"], 100000)

        def handler_no_decl(url, data=None, json=None):
            if "CAutInicio" in url:
                return _FakeResponse(200, text="<html>ok</html>")
            if "getDeclaracionConEstados" in url:
                return _FakeResponse(200, json_data={"data": [], "metaData": {"errors": None}})
            if "getDeclaracionVigente" in url:
                return _FakeResponse(200, json_data={"data": {"existe": False}, "metaData": {"errors": None}})
            return _FakeResponse(
                200,
                json_data={"data": {"tipopropuesta": 48, "listCodPropuestos": []}, "metaData": {"errors": None}},
            )

        fake_no, _ = _crear_cliente_sii_falso(cookies=[_FakeCookie("TOKEN", "tok_f29")], handler=handler_no_decl)
        with patch("conectores_chile.sii.rcv.httpx.Client", fake_no):
            con2 = ConectorTributarioSII(sandbox=False)
            est2 = con2.consultar_estado_f29("76.111.111-6", clave="sec", anio=2026, mes=11)
            prop2 = con2.consultar_propuesta_f29("76.111.111-6", clave="sec", anio=2026, mes=11)
        self.assertFalse(est2["declarado"])
        self.assertEqual(est2["estado_sii"], "NO_DECLARADO")
        self.assertFalse(prop2["disponible"])

    def test_cliente_sii_consultar_estado_dte_glosa_estado_y_err(self):
        def fake_transport(url, data, headers, timeout):
            xml_inner = (
                "<RESPUESTA><RESP_HDR>"
                "<ESTADO>DNK</ESTADO>"
                "<GLOSA_ESTADO>DTE No Recibido</GLOSA_ESTADO>"
                "<GLOSA_ERR>Documento no encontrado</GLOSA_ERR>"
                "<ERR_CODE>12</ERR_CODE>"
                "<NUM_ATENCION>777</NUM_ATENCION>"
                "</RESP_HDR></RESPUESTA>"
            )
            import html
            soap = (
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<SOAP-ENV:Envelope xmlns:SOAP-ENV="http://schemas.xmlsoap.org/soap/envelope/">'
                '<SOAP-ENV:Body><m:getEstDteResponse xmlns:m="https://maullin.sii.cl/DTEWS/QueryEstDte.jws">'
                f"<getEstDteReturn>{html.escape(xml_inner)}</getEstDteReturn>"
                "</m:getEstDteResponse></SOAP-ENV:Body></SOAP-ENV:Envelope>"
            )
            return soap.encode("utf-8")

        cli = ClienteSII(ambiente="certificacion", min_intervalo_seg=0, transporte_http=fake_transport)
        st = cli.consultar_estado_dte("11.111.111-1", "76.111.111-6", "76.222.222-1", 33, 1, "2026-12-12", 11900, token="TK1")
        self.assertEqual(st.estado, "DNK")
        self.assertEqual(st.glosa, "DTE No Recibido (Documento no encontrado)")
        self.assertEqual(st.err_code, "12")
        self.assertEqual(st.num_atencion, "777")

    def test_f29_campos_reales_sii_validacion_pdf_y_descarga_http(self):
        import io
        import tempfile
        from pathlib import Path
        from reportlab.pdfgen import canvas
        from conectores_chile.sii import validar_pdf_f29_bytes

        # 1. Validación estricta de bytes PDF (rechaza 0 bytes, HTML y stream truncado sin %%EOF)
        with self.assertRaises(ValueError) as ctx0:
            validar_pdf_f29_bytes(b"")
        self.assertIn("vacío", str(ctx0.exception))

        buf = io.BytesIO()
        c = canvas.Canvas(buf, pageCompression=0)
        c.drawString(72, 780, "SERVICIO DE IMPUESTOS INTERNOS - FORMULARIO 29")
        c.drawString(72, 760, "FOLIO 9509389346 - RUT 78.533.662-3 - PERIODO 202611")
        for idx in range(45):
            c.drawString(72, 740 - idx * 14, f"CODIGO {500 + idx}: DETALLE DECLARACION MENSUAL F29 MONTO DETERMINADO $1.679")
        c.showPage()
        c.save()
        pdf_integro = buf.getvalue()
        self.assertGreaterEqual(len(pdf_integro), 4096)

        meta_ok = validar_pdf_f29_bytes(pdf_integro, folio="9509389346")
        self.assertTrue(meta_ok["valido"])
        self.assertTrue(meta_ok["tiene_eof"])

        truncado = pdf_integro[:-250]  # simula el corte de popup Apache FOP sin %%EOF (5.988 bytes del 19-12)
        with self.assertRaises(ValueError) as ctx_tr:
            validar_pdf_f29_bytes(truncado, folio="9509389346")
        self.assertIn("%%EOF", str(ctx_tr.exception))

        with self.assertRaises(ValueError) as ctx_fol:
            validar_pdf_f29_bytes(pdf_integro, folio="1111111111")
        self.assertIn("folio", str(ctx_fol.exception))

        # 2. consultar_estado_f29 con claves reales SII (declFechaCreacion, monto float, estado, codigo) + descargar_pdf_f29
        class _FakeBinResponse(_FakeResponse):
            def __init__(self, status_code=200, content=b"", json_data=None, text=""):
                super().__init__(status_code=status_code, json_data=json_data, text=text)
                self.content = content

        urls_get: list[str] = []

        class _FakeClientConGet:
            def __init__(self, *args, **kwargs):
                self.cookies = type("C", (), {"jar": [_FakeCookie("TOKEN", "tok_f29_pdf")]})()

            def post(self, url, data=None, json=None, headers=None, **kwargs):
                if "CAutInicio" in url:
                    return _FakeBinResponse(200, text="<html>ok</html>")
                return _FakeBinResponse(
                    200,
                    json_data={
                        "data": [
                            {
                                "estadoDeclaracionId": 1,
                                "enNegocio": True,
                                "codigo": 894671688,
                                "folio": 9509389346,
                                "declFechaCreacion": "14/12/2026",
                                "monto": 1679.0,
                                "estado": "Vigente",
                            }
                        ],
                        "metaData": {"errors": None},
                    },
                )

            def get(self, url, params=None, headers=None, **kwargs):
                urls_get.append(url)
                if url.endswith("rfiConsultarFormulario.html"):
                    return _FakeBinResponse(200, text="<html>rfi</html>")
                return _FakeBinResponse(200, content=pdf_integro)

            def close(self):
                pass

        with patch("conectores_chile.sii.rcv.httpx.Client", _FakeClientConGet):
            con = ConectorTributarioSII(sandbox=False)
            est = con.consultar_estado_f29("78.533.662-3", clave="sec", anio=2026, mes=11)
            self.assertTrue(est["declarado"])
            self.assertEqual(est["folio"], "9509389346")
            self.assertEqual(est["fecha_presentacion"], "14/12/2026")
            self.assertEqual(est["monto_pagado"], 1679)
            self.assertEqual(est["codigo_interno"], "894671688")

            with tempfile.TemporaryDirectory() as tmp:
                dest = Path(tmp) / "F29_202611_folio_9509389346.pdf"
                res_dl = con.descargar_pdf_f29(
                    "78.533.662-3",
                    clave="sec",
                    anio=2026,
                    mes=11,
                    tipo="compacto",
                    ruta_destino=dest,
                )
                self.assertTrue(res_dl["descargado"])
                self.assertTrue(dest.is_file())
                self.assertEqual(dest.stat().st_size, len(pdf_integro))
                form_urls = [u for u in urls_get if "formCompacto" in u]
                self.assertEqual(len(form_urls), 1)
                self.assertIn("codInt=894671688", form_urls[0])
                self.assertIn("folio=9509389346", form_urls[0])


if __name__ == "__main__":
    unittest.main()

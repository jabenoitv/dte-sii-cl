"""Conector de Registro de Compras y Ventas (RCV) del SII.

Permite consultar el resumen y detalle oficial del RCV en formato estructurado (JSON),
calcular el semáforo legal de los 8 días (Ley 19.983) para facturas recibidas y operar
tanto en modo producción (Zeus SII) como en Sandbox de desarrollo.
"""
from __future__ import annotations

import datetime
import re
import uuid
from typing import Any, Dict, List, Optional
import httpx


URL_ZEUS_LOGIN = "https://zeusr.sii.cl/cgi_AUT2000/CAutInicio.cgi"
URL_FACADE_BASE = "https://www4.sii.cl/consdcvinternetui/services/data/facadeService"
NS_GET_RESUMEN = "cl.sii.sdi.lob.diii.consdcv.data.api.interfaces.FacadeService/getResumen"
NS_GET_DETALLE = "cl.sii.sdi.lob.diii.consdcv.data.api.interfaces.FacadeService/getDetalle"

NOMBRES_TIPO_DTE = {
    33: "Factura Electrónica",
    34: "Factura No Afecta o Exenta Electrónica",
    43: "Liquidación Factura Electrónica",
    46: "Factura de Compra Electrónica",
    52: "Guía de Despacho Electrónica",
    56: "Nota de Débito Electrónica",
    61: "Nota de Crédito Electrónica",
}


def limpiar_rut(rut_str: str) -> tuple[str, str]:
    """Separa un RUT en cuerpo numérico y dígito verificador en mayúscula."""
    limpio = re.sub(r"[^0-9kK]", "", str(rut_str).strip())
    if len(limpio) < 2:
        raise ValueError(f"RUT inválido: '{rut_str}'")
    cuerpo = limpio[:-1].lstrip("0")
    dv = limpio[-1].upper()
    return cuerpo, dv


class SesionSII:
    """Maneja la sesión autenticada ante zeusr.sii.cl y el portal www4.sii.cl."""

    def __init__(self, timeout: float = 15.0):
        self.timeout = timeout
        self.client = httpx.Client(
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
                "Accept": "application/json, text/plain, */*",
                "Accept-Language": "es-CL,es;q=0.9",
            },
            follow_redirects=True,
            timeout=timeout,
        )
        self.rut_cuerpo: Optional[str] = None
        self.dv: Optional[str] = None
        self.autenticado: bool = False

    def iniciar_sesion(self, rut: str, clave: str) -> bool:
        """Autentica contra zeusr.sii.cl mediante RUT y Clave Tributaria."""
        cuerpo, dv = limpiar_rut(rut)
        self.rut_cuerpo = cuerpo
        self.dv = dv

        payload = {
            "rut": cuerpo,
            "dv": dv,
            "referencia": "https://www4.sii.cl/consdcvinternetui/",
            "411": "",
            "rutcntr": f"{cuerpo}-{dv}",
            "clave": clave,
        }

        resp = self.client.post(URL_ZEUS_LOGIN, data=payload)
        texto = resp.text

        # Si el SII devuelve mensaje de error en la página de respuesta
        if "El RUT ingresado" in texto or "Clave Secreta errónea" in texto or "clave errónea" in texto.lower():
            self.autenticado = False
            # Intentar extraer mensaje
            m = re.search(r'<div id="titulo">(.*?)</div>', texto, re.S)
            err_msg = m.group(1).replace("<br>", " ").strip() if m else "Credenciales tributarias inválidas ante el SII"
            raise ValueError(f"Error de autenticación SII: {err_msg}")

        # Comprobar cookies de sesión
        cookies = [c.name for c in self.client.cookies.jar]
        if any("TOKEN" in c.upper() or "RUT_NS" in c.upper() for c in cookies) or resp.status_code in (200, 302):
            self.autenticado = True
            return True

        self.autenticado = False
        return False

    def cerrar(self):
        self.client.close()


class ConectorRCV:
    """Cliente para consulta del Registro de Compras y Ventas del SII."""

    def __init__(self, sandbox: bool = False):
        self.sandbox = sandbox

    def obtener_resumen(
        self,
        rut: str,
        clave: Optional[str] = None,
        periodo: Optional[str] = None,
        operacion: str = "COMPRA",
    ) -> Dict[str, Any]:
        """Obtiene el resumen consolidado del RCV para un período (AAAAMM)."""
        cuerpo, dv = limpiar_rut(rut)
        op_norm = operacion.upper().strip()
        if op_norm not in ("COMPRA", "VENTA"):
            raise ValueError("operacion debe ser 'COMPRA' o 'VENTA'")

        if not periodo:
            hoy = datetime.date.today()
            periodo = f"{hoy.year:04d}{hoy.month:02d}"
        else:
            periodo = re.sub(r"\D", "", periodo)
            if len(periodo) != 6:
                raise ValueError("periodo debe tener formato AAAAMM (ej. '202611')")

        if self.sandbox or not clave:
            return self._generar_resumen_sandbox(cuerpo, dv, periodo, op_norm)

        # Consulta real al SII
        sesion = SesionSII()
        try:
            sesion.iniciar_sesion(f"{cuerpo}-{dv}", clave)
            url_rpc = f"{URL_FACADE_BASE}/getResumen"
            req_body = {
                "metaData": {
                    "namespace": NS_GET_RESUMEN,
                    "conversationId": "1",
                    "transactionId": str(uuid.uuid4()),
                    "page": None,
                },
                "data": {
                    "rutEmisor": cuerpo,
                    "dvEmisor": dv,
                    "ptributario": periodo,
                    "estadoContab": "REGISTRO",
                    "operacion": op_norm,
                    "busquedaInicial": True,
                },
            }

            resp = sesion.client.post(url_rpc, json=req_body)
            if resp.status_code != 200:
                raise RuntimeError(f"Error HTTP {resp.status_code} desde endpoint RCV del SII: {resp.text[:200]}")

            data = resp.json()
            return self._normalizar_resumen_sii(data, cuerpo, dv, periodo, op_norm)
        finally:
            sesion.cerrar()

    def obtener_detalle(
        self,
        rut: str,
        clave: Optional[str] = None,
        periodo: Optional[str] = None,
        operacion: str = "COMPRA",
        cod_tipo_doc: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Obtiene el detalle individual de documentos del RCV con cálculo de semáforo de 8 días."""
        cuerpo, dv = limpiar_rut(rut)
        op_norm = operacion.upper().strip()

        if not periodo:
            hoy = datetime.date.today()
            periodo = f"{hoy.year:04d}{hoy.month:02d}"
        else:
            periodo = re.sub(r"\D", "", periodo)

        if self.sandbox or not clave:
            return self._generar_detalle_sandbox(cuerpo, dv, periodo, op_norm, cod_tipo_doc)

        sesion = SesionSII()
        try:
            sesion.iniciar_sesion(f"{cuerpo}-{dv}", clave)
            metodo = "getDetalleCompra" if op_norm == "COMPRA" else "getDetalleVenta"
            url_rpc = f"{URL_FACADE_BASE}/{metodo}"
            req_body = {
                "metaData": {
                    "namespace": f"cl.sii.sdi.lob.diii.consdcv.data.api.interfaces.FacadeService/{metodo}",
                    "conversationId": "1",
                    "transactionId": str(uuid.uuid4()),
                    "page": None,
                },
                "data": {
                    "rutEmisor": cuerpo,
                    "dvEmisor": dv,
                    "ptributario": periodo,
                    "codTipoDoc": cod_tipo_doc or 0,
                    "estadoContab": "REGISTRO",
                    "operacion": op_norm,
                },
            }

            resp = sesion.client.post(url_rpc, json=req_body)
            if resp.status_code != 200:
                raise RuntimeError(f"Error HTTP {resp.status_code} en detalle RCV: {resp.text[:200]}")

            data = resp.json()
            return self._normalizar_detalle_sii(data, cuerpo, dv, periodo, op_norm)
        finally:
            sesion.cerrar()

    def _normalizar_resumen_sii(self, raw: dict, rut: str, dv: str, periodo: str, operacion: str) -> Dict[str, Any]:
        lista = raw.get("data")
        if isinstance(lista, dict):
            lista = lista.get("data", [])
        if not isinstance(lista, list):
            lista = []

        totales = {"total_documentos": 0, "monto_neto": 0, "monto_iva": 0, "monto_total": 0}
        desglose = []

        for item in lista:
            cod = item.get("rsmnTipoDocInteger") or item.get("dcvTipoDoc") or 0
            n_docs = item.get("rsmnTotDoc") or item.get("cantidad") or 0
            neto = item.get("rsmnMntNeto") or item.get("montoNeto") or 0
            iva = item.get("rsmnMntIVA") or item.get("montoIVA") or 0
            total = item.get("rsmnMntTotal") or item.get("montoTotal") or 0

            totales["total_documentos"] += n_docs
            totales["monto_neto"] += neto
            totales["monto_iva"] += iva
            totales["monto_total"] += total

            desglose.append({
                "codigo_tipo_dte": cod,
                "nombre_tipo_dte": NOMBRES_TIPO_DTE.get(cod, item.get("dcvNombreTipoDoc") or f"DTE {cod}"),
                "cantidad_documentos": n_docs,
                "monto_neto": neto,
                "monto_iva": iva,
                "monto_total": total,
            })

        return {
            "rut": f"{rut}-{dv}",
            "periodo": periodo,
            "operacion": operacion,
            "ambiente": "PRODUCCION_SII",
            "totales": totales,
            "por_tipo_documento": desglose,
        }

    def _normalizar_detalle_sii(self, raw: dict, rut: str, dv: str, periodo: str, operacion: str) -> Dict[str, Any]:
        lista = raw.get("data")
        if isinstance(lista, dict):
            lista = lista.get("data", [])
        if not isinstance(lista, list):
            lista = []

        documentos = []
        hoy = datetime.date.today()

        for d in lista:
            folio = d.get("folio") or d.get("dcvFolio") or 0
            cod_dte = d.get("tipoDoc") or d.get("dcvTipoDoc") or 33
            fch_emision = d.get("fchEmision") or d.get("dcvFchEmis") or ""
            fch_recepcion = d.get("fchRecep") or d.get("dcvFchRecep") or fch_emision
            rut_contraparte = f"{d.get('rutContraparte', '')}-{d.get('dvContraparte', '')}"
            razon_social = d.get("rznSocContraparte") or d.get("dcvRznSoc") or "NO ESPECIFICADA"
            neto = d.get("mntNeto") or d.get("montoNeto") or 0
            iva = d.get("mntIVA") or d.get("montoIVA") or 0
            total = d.get("mntTotal") or d.get("montoTotal") or 0
            estado_acuse = d.get("estadoAcuse") or d.get("dcvEstado") or "SIN_ACCION"

            doc_dict = {
                "folio": folio,
                "codigo_tipo_dte": cod_dte,
                "nombre_tipo_dte": NOMBRES_TIPO_DTE.get(cod_dte, f"DTE {cod_dte}"),
                "contraparte_rut": rut_contraparte,
                "contraparte_razon_social": razon_social,
                "fecha_emision": fch_emision,
                "fecha_recepcion_sii": fch_recepcion,
                "monto_neto": neto,
                "monto_iva": iva,
                "monto_total": total,
                "estado_acuse": estado_acuse,
            }

            # Si es compra y factura con crédito fiscal (33, 34, 43), calcular semáforo legal de 8 días
            if operacion == "COMPRA" and cod_dte in (33, 34, 43):
                dias_restantes, estado_semaforo = self._calcular_semaforo_8dias(fch_recepcion, estado_acuse, hoy)
                doc_dict["semaforo_8dias"] = {
                    "dias_restantes": dias_restantes,
                    "estado": estado_semaforo,
                    "aplica_ley_19983": True,
                }
            else:
                doc_dict["semaforo_8dias"] = None

            documentos.append(doc_dict)

        return {
            "rut": f"{rut}-{dv}",
            "periodo": periodo,
            "operacion": operacion,
            "ambiente": "PRODUCCION_SII",
            "cantidad_registros": len(documentos),
            "documentos": documentos,
        }

    @staticmethod
    def _calcular_semaforo_8dias(fch_recepcion_str: str, estado_acuse: str, hoy: datetime.date) -> tuple[int, str]:
        """Calcula los días restantes del plazo legal de 8 días corridos (Ley 19.983)."""
        if estado_acuse in ("ACEPTADO", "RECLAMADO", "ACD", "RCD", "RFP", "RFT"):
            return 0, f"RESUELTO_{estado_acuse}"

        try:
            # Formatos comunes: YYYY-MM-DD o DD-MM-YYYY
            if "-" in fch_recepcion_str:
                partes = fch_recepcion_str.split(" ")[0].split("-")
                if len(partes[0]) == 4:
                    fch = datetime.date(int(partes[0]), int(partes[1]), int(partes[2]))
                else:
                    fch = datetime.date(int(partes[2]), int(partes[1]), int(partes[0]))
            else:
                fch = hoy
        except Exception:
            fch = hoy

        dias_transcurridos = (hoy - fch).days
        dias_restantes = 8 - dias_transcurridos

        if dias_restantes <= 0:
            return 0, "VENCIDO_ACEPTACION_TACITA"
        elif dias_restantes <= 2:
            return dias_restantes, "CRITICO_POR_VENCER"
        elif dias_restantes <= 4:
            return dias_restantes, "ALERTA_MEDIA"
        return dias_restantes, "VIGENTE"

    def _generar_resumen_sandbox(self, rut: str, dv: str, periodo: str, operacion: str) -> Dict[str, Any]:
        """Genera un resumen simulado y realista para pruebas de integración."""
        if operacion == "COMPRA":
            desglose = [
                {"codigo_tipo_dte": 33, "nombre_tipo_dte": "Factura Electrónica", "cantidad_documentos": 14, "monto_neto": 8450000, "monto_iva": 1605500, "monto_total": 10055500},
                {"codigo_tipo_dte": 34, "nombre_tipo_dte": "Factura No Afecta o Exenta Electrónica", "cantidad_documentos": 2, "monto_neto": 420000, "monto_iva": 0, "monto_total": 420000},
                {"codigo_tipo_dte": 61, "nombre_tipo_dte": "Nota de Crédito Electrónica", "cantidad_documentos": 1, "monto_neto": -250000, "monto_iva": -47500, "monto_total": -297500},
            ]
        else:
            desglose = [
                {"codigo_tipo_dte": 33, "nombre_tipo_dte": "Factura Electrónica", "cantidad_documentos": 6, "monto_neto": 14800000, "monto_iva": 2812000, "monto_total": 17612000},
                {"codigo_tipo_dte": 61, "nombre_tipo_dte": "Nota de Crédito Electrónica", "cantidad_documentos": 1, "monto_neto": -120000, "monto_iva": -22800, "monto_total": -142800},
            ]

        totales = {
            "total_documentos": sum(d["cantidad_documentos"] for d in desglose),
            "monto_neto": sum(d["monto_neto"] for d in desglose),
            "monto_iva": sum(d["monto_iva"] for d in desglose),
            "monto_total": sum(d["monto_total"] for d in desglose),
        }

        return {
            "rut": f"{rut}-{dv}",
            "periodo": periodo,
            "operacion": operacion,
            "ambiente": "SANDBOX_SIMULACION",
            "totales": totales,
            "por_tipo_documento": desglose,
        }

    def _generar_detalle_sandbox(self, rut: str, dv: str, periodo: str, operacion: str, cod_tipo_doc: Optional[int]) -> Dict[str, Any]:
        """Genera una nómina realista de DTEs simulados con semáforo de 8 días."""
        hoy = datetime.date.today()
        docs = []

        if operacion == "COMPRA":
            ejemplos = [
                (14205, 33, (hoy - datetime.timedelta(days=1)).isoformat(), "76.123.456-0", "DISTRIBUIDORA INDUSTRIAL SUR LTDA", 1250000, 237500, 1487500, "SIN_ACCION"),
                (8931, 33, (hoy - datetime.timedelta(days=6)).isoformat(), "96.555.888-8", "SERVICIOS DE TELECOMUNICACIONES ENTEL S.A.", 480000, 91200, 571200, "PENDIENTE"),
                (1104, 33, (hoy - datetime.timedelta(days=7)).isoformat(), "77.999.111-3", "MAESTRANZA Y METALURGICA CENTRAL SPA", 2900000, 551000, 3451000, "SIN_ACCION"),
                (3490, 61, (hoy - datetime.timedelta(days=3)).isoformat(), "76.123.456-0", "DISTRIBUIDORA INDUSTRIAL SUR LTDA", -150000, -28500, -178500, "ACEPTADO"),
            ]
        else:
            ejemplos = [
                (101, 33, (hoy - datetime.timedelta(days=2)).isoformat(), "76.888.999-6", "ILUSTRE MUNICIPALIDAD DE RANCAGUA", 5400000, 1026000, 6426000, "ACEPTADO"),
                (102, 33, (hoy - datetime.timedelta(days=4)).isoformat(), "78.111.222-4", "AGRICOLA Y COMERCIAL EL ROBLE S.A.", 3200000, 608000, 3808000, "PENDIENTE"),
            ]

        for folio, cod, fch, contra_rut, rzn, neto, iva, tot, est in ejemplos:
            if cod_tipo_doc and cod != cod_tipo_doc:
                continue
            dias_rest, semaforo = self._calcular_semaforo_8dias(fch, est, hoy) if operacion == "COMPRA" and cod == 33 else (None, None)
            docs.append({
                "folio": folio,
                "codigo_tipo_dte": cod,
                "nombre_tipo_dte": NOMBRES_TIPO_DTE.get(cod, f"DTE {cod}"),
                "contraparte_rut": contra_rut,
                "contraparte_razon_social": rzn,
                "fecha_emision": fch,
                "fecha_recepcion_sii": fch,
                "monto_neto": neto,
                "monto_iva": iva,
                "monto_total": tot,
                "estado_acuse": est,
                "semaforo_8dias": {
                    "dias_restantes": dias_rest,
                    "estado": semaforo,
                    "aplica_ley_19983": True,
                } if semaforo else None,
            })

        return {
            "rut": f"{rut}-{dv}",
            "periodo": periodo,
            "operacion": operacion,
            "ambiente": "SANDBOX_SIMULACION",
            "cantidad_registros": len(docs),
            "documentos": docs,
        }

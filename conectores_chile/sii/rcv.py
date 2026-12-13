"""Conector de Registro de Compras y Ventas (RCV) del SII.

Permite consultar el resumen y detalle oficial del RCV en formato estructurado (JSON),
calcular el semáforo legal de los 8 días (Ley 19.983) para facturas recibidas y operar
tanto en modo producción (Zeus SII) como en Sandbox de desarrollo explícito.
"""
from __future__ import annotations

import calendar
import datetime
import re
import uuid
from typing import Any, Dict, Optional
import httpx


URL_ZEUS_LOGIN = "https://zeusr.sii.cl/cgi_AUT2000/CAutInicio.cgi"
URL_FACADE_BASE = "https://www4.sii.cl/consdcvinternetui/services/data/facadeService"
NS_GET_RESUMEN = "cl.sii.sdi.lob.diii.consdcv.data.api.interfaces.FacadeService/getResumen"
NS_GET_DETALLE = "cl.sii.sdi.lob.diii.consdcv.data.api.interfaces.FacadeService/getDetalle"

NOMBRES_TIPO_DTE = {
    33: "Factura Electrónica",
    34: "Factura No Afecta o Exenta Electrónica",
    39: "Boleta Electrónica",
    41: "Boleta No Afecta o Exenta Electrónica",
    43: "Liquidación Factura Electrónica",
    46: "Factura de Compra Electrónica",
    48: "Comprobante de Pago Electrónico",
    52: "Guía de Despacho Electrónica",
    56: "Nota de Débito Electrónica",
    61: "Nota de Crédito Electrónica",
}


def _ultimo_dia_periodo(periodo: str) -> str:
    """Retorna YYYY-MM-DD del último día del período AAAAMM."""
    p = re.sub(r"\D", "", str(periodo or ""))
    if len(p) == 6:
        anio, mes = int(p[:4]), int(p[4:6])
        if 1 <= mes <= 12:
            ult = calendar.monthrange(anio, mes)[1]
            return f"{anio:04d}-{mes:02d}-{ult:02d}"
    return datetime.date.today().isoformat()


def _normalizar_fecha_iso(valor: Any, periodo: str) -> str:
    """Normaliza DD/MM/YYYY[ HH:MM:SS] o YYYY-MM-DD a YYYY-MM-DD; fallback al fin de período."""
    txt = str(valor or "").strip()
    if not txt:
        return _ultimo_dia_periodo(periodo)
    solo_fecha = txt.split(" ")[0].strip()
    if "/" in solo_fecha:
        partes = solo_fecha.split("/")
        if len(partes) == 3:
            if len(partes[0]) == 4:
                return f"{int(partes[0]):04d}-{int(partes[1]):02d}-{int(partes[2]):02d}"
            return f"{int(partes[2]):04d}-{int(partes[1]):02d}-{int(partes[0]):02d}"
    if "-" in solo_fecha:
        partes = solo_fecha.split("-")
        if len(partes) == 3:
            if len(partes[0]) == 4:
                return f"{int(partes[0]):04d}-{int(partes[1]):02d}-{int(partes[2]):02d}"
            return f"{int(partes[2]):04d}-{int(partes[1]):02d}-{int(partes[0]):02d}"
    return _ultimo_dia_periodo(periodo)


def limpiar_rut(rut_str: str) -> tuple[str, str]:
    """Separa un RUT en cuerpo numérico y dígito verificador en mayúscula."""
    limpio = re.sub(r"[^0-9kK]", "", str(rut_str).strip())
    if len(limpio) < 2:
        raise ValueError(f"RUT inválido: '{rut_str}'")
    cuerpo = limpio[:-1].lstrip("0")
    dv = limpio[-1].upper()
    return cuerpo, dv


def _primer_int(d: dict, *claves: str) -> int:
    """Retorna el primer valor numérico presente en `d` respetando 0 explícito."""
    for c in claves:
        if c in d and d[c] is not None:
            try:
                return int(d[c])
            except (TypeError, ValueError):
                continue
    return 0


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
        self.token: str = ""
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
            m = re.search(r'<div id="titulo">(.*?)</div>', texto, re.S)
            err_msg = m.group(1).replace("<br>", " ").strip() if m else "Credenciales tributarias inválidas ante el SII"
            raise ValueError(f"Error de autenticación SII: {err_msg}")

        # Extraer cookie TOKEN requerida como conversationId por consdcvinternetui
        token = next((c.value for c in self.client.cookies.jar if c.name == "TOKEN" and c.value), "")
        if not token:
            self.autenticado = False
            raise RuntimeError("Sesión SII sin cookie TOKEN tras login")

        self.token = token
        self.autenticado = True
        return True

    def cerrar(self):
        self.client.close()


class ConectorRCV:
    """Cliente para consulta del Registro de Compras y Ventas del SII."""

    def __init__(self, sandbox: bool = False):
        self.sandbox = sandbox

    @staticmethod
    def _normalizar_periodo(periodo: Optional[str]) -> str:
        if not periodo:
            hoy = datetime.date.today()
            return f"{hoy.year:04d}{hoy.month:02d}"
        limpio = re.sub(r"\D", "", periodo)
        if len(limpio) != 6:
            raise ValueError("periodo debe tener formato AAAAMM (ej. '202611')")
        return limpio

    def _post_resumen_con_sesion(
        self,
        sesion: SesionSII,
        cuerpo: str,
        dv: str,
        periodo: str,
        op_norm: str,
        estado_contab: str,
    ) -> Dict[str, Any]:
        url_rpc = f"{URL_FACADE_BASE}/getResumen"
        req_body = {
            "metaData": {
                "namespace": NS_GET_RESUMEN,
                "conversationId": sesion.token,
                "transactionId": str(uuid.uuid4()),
                "page": None,
            },
            "data": {
                "rutEmisor": cuerpo,
                "dvEmisor": dv,
                "ptributario": periodo,
                "estadoContab": estado_contab,
                "operacion": op_norm,
                "busquedaInicial": True,
            },
        }
        resp = sesion.client.post(url_rpc, json=req_body)
        if resp.status_code != 200:
            raise RuntimeError(f"Error HTTP {resp.status_code} desde endpoint RCV del SII: {resp.text[:200]}")
        data = resp.json()
        return self._normalizar_resumen_sii(data, cuerpo, dv, periodo, op_norm)

    def _post_detalle_con_sesion(
        self,
        sesion: SesionSII,
        cuerpo: str,
        dv: str,
        periodo: str,
        op_norm: str,
        cod_tipo_doc: Optional[int],
        estado_contab: str,
    ) -> Dict[str, Any]:
        metodo = "getDetalleCompra" if op_norm == "COMPRA" else "getDetalleVenta"
        url_rpc = f"{URL_FACADE_BASE}/{metodo}"
        req_body = {
            "metaData": {
                "namespace": f"cl.sii.sdi.lob.diii.consdcv.data.api.interfaces.FacadeService/{metodo}",
                "conversationId": sesion.token,
                "transactionId": str(uuid.uuid4()),
                "page": None,
            },
            "data": {
                "rutEmisor": cuerpo,
                "dvEmisor": dv,
                "ptributario": periodo,
                "codTipoDoc": cod_tipo_doc or 0,
                "estadoContab": estado_contab,
                "operacion": op_norm,
            },
        }
        resp = sesion.client.post(url_rpc, json=req_body)
        if resp.status_code != 200:
            raise RuntimeError(f"Error HTTP {resp.status_code} en detalle RCV: {resp.text[:200]}")
        data = resp.json()
        return self._normalizar_detalle_sii(data, cuerpo, dv, periodo, op_norm, cod_tipo_doc=cod_tipo_doc)

    def obtener_resumen(
        self,
        rut: str,
        clave: Optional[str] = None,
        periodo: Optional[str] = None,
        operacion: str = "COMPRA",
        estado_contab: str = "REGISTRO",
    ) -> Dict[str, Any]:
        """Obtiene el resumen consolidado del RCV para un período (AAAAMM)."""
        cuerpo, dv = limpiar_rut(rut)
        op_norm = operacion.upper().strip()
        if op_norm not in ("COMPRA", "VENTA"):
            raise ValueError("operacion debe ser 'COMPRA' o 'VENTA'")

        periodo = self._normalizar_periodo(periodo)
        estado_norm = (estado_contab or "REGISTRO").upper().strip()

        if self.sandbox:
            return self._generar_resumen_sandbox(cuerpo, dv, periodo, op_norm)
        if not clave:
            raise ValueError(
                "Se requiere 'clave' tributaria para consultar el RCV del SII en vivo "
                "(o instanciar ConectorRCV(sandbox=True))."
            )

        sesion = SesionSII()
        try:
            sesion.iniciar_sesion(f"{cuerpo}-{dv}", clave)
            return self._post_resumen_con_sesion(sesion, cuerpo, dv, periodo, op_norm, estado_norm)
        finally:
            sesion.cerrar()

    def obtener_detalle(
        self,
        rut: str,
        clave: Optional[str] = None,
        periodo: Optional[str] = None,
        operacion: str = "COMPRA",
        cod_tipo_doc: Optional[int] = None,
        estado_contab: str = "REGISTRO",
    ) -> Dict[str, Any]:
        """Obtiene el detalle individual de documentos del RCV con cálculo de semáforo de 8 días."""
        cuerpo, dv = limpiar_rut(rut)
        op_norm = operacion.upper().strip()
        if op_norm not in ("COMPRA", "VENTA"):
            raise ValueError("operacion debe ser 'COMPRA' o 'VENTA'")

        periodo = self._normalizar_periodo(periodo)
        estado_norm = (estado_contab or "REGISTRO").upper().strip()

        if self.sandbox:
            return self._generar_detalle_sandbox(cuerpo, dv, periodo, op_norm, cod_tipo_doc)
        if not clave:
            raise ValueError(
                "Se requiere 'clave' tributaria para consultar el RCV del SII en vivo "
                "(o instanciar ConectorRCV(sandbox=True))."
            )

        sesion = SesionSII()
        try:
            sesion.iniciar_sesion(f"{cuerpo}-{dv}", clave)
            return self._post_detalle_con_sesion(sesion, cuerpo, dv, periodo, op_norm, cod_tipo_doc, estado_norm)
        finally:
            sesion.cerrar()

    def obtener_periodo_completo(
        self,
        rut: str,
        clave: Optional[str] = None,
        periodo: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Consulta en una sola sesión SII: COMPRA (REGISTRO + PENDIENTE) y VENTA (REGISTRO) + detalles."""
        cuerpo, dv = limpiar_rut(rut)
        periodo = self._normalizar_periodo(periodo)
        consultado_en = datetime.datetime.now().isoformat(timespec="seconds")

        if self.sandbox:
            cr_res = self._generar_resumen_sandbox(cuerpo, dv, periodo, "COMPRA")
            cr_det = self._generar_detalle_sandbox(cuerpo, dv, periodo, "COMPRA", None)
            cp_res = {
                "rut": f"{cuerpo}-{dv}",
                "periodo": periodo,
                "operacion": "COMPRA",
                "ambiente": "SANDBOX_SIMULACION",
                "cod_respuesta": 3,
                "totales": {"total_documentos": 0, "monto_exento": 0, "monto_neto": 0, "monto_iva": 0, "monto_total": 0},
                "por_tipo_documento": [],
            }
            vr_res = self._generar_resumen_sandbox(cuerpo, dv, periodo, "VENTA")
            vr_det = self._generar_detalle_sandbox(cuerpo, dv, periodo, "VENTA", None)
            return {
                "rut": f"{cuerpo}-{dv}",
                "periodo": periodo,
                "ambiente": "SANDBOX_SIMULACION",
                "consultado_en": consultado_en,
                "compras_registro": {"resumen": cr_res, "documentos": cr_det.get("documentos", [])},
                "compras_pendiente": {"resumen": cp_res, "documentos": []},
                "ventas_registro": {"resumen": vr_res, "documentos": vr_det.get("documentos", [])},
            }

        if not clave:
            raise ValueError(
                "Se requiere 'clave' tributaria para consultar el RCV del SII en vivo "
                "(o instanciar ConectorRCV(sandbox=True))."
            )

        sesion = SesionSII()
        try:
            sesion.iniciar_sesion(f"{cuerpo}-{dv}", clave)

            def _leer_bloque(op: str, est: str) -> dict:
                resumen = self._post_resumen_con_sesion(sesion, cuerpo, dv, periodo, op, est)
                docs_totales: list[dict] = []
                for item in resumen.get("por_tipo_documento", []):
                    cod = int(item.get("codigo_tipo_dte") or 0)
                    cant = int(item.get("cantidad_documentos") or 0)
                    if cod and cant > 0:
                        det = self._post_detalle_con_sesion(sesion, cuerpo, dv, periodo, op, cod, est)
                        docs_totales.extend(det.get("documentos", []))
                return {"resumen": resumen, "documentos": docs_totales}

            return {
                "rut": f"{cuerpo}-{dv}",
                "periodo": periodo,
                "ambiente": "PRODUCCION_SII",
                "consultado_en": consultado_en,
                "compras_registro": _leer_bloque("COMPRA", "REGISTRO"),
                "compras_pendiente": _leer_bloque("COMPRA", "PENDIENTE"),
                "ventas_registro": _leer_bloque("VENTA", "REGISTRO"),
            }
        finally:
            sesion.cerrar()

    @staticmethod
    def _validar_resp_estado(raw: dict) -> int:
        resp_estado = raw.get("respEstado") or {}
        if isinstance(resp_estado, dict) and "codRespuesta" in resp_estado and resp_estado["codRespuesta"] is not None:
            cod = int(resp_estado["codRespuesta"])
            if cod not in (0, 3):
                msge = resp_estado.get("msgeRespuesta") or resp_estado.get("codError") or "Error desconocido"
                raise RuntimeError(f"SII RCV error cod={cod}: {msge}")
            return cod
        return 0

    def _normalizar_resumen_sii(self, raw: dict, rut: str, dv: str, periodo: str, operacion: str) -> Dict[str, Any]:
        cod_resp = self._validar_resp_estado(raw)
        lista = raw.get("data")
        if isinstance(lista, dict):
            lista = lista.get("data", [])
        if not isinstance(lista, list):
            lista = []

        totales = {
            "total_documentos": 0,
            "monto_exento": 0,
            "monto_neto": 0,
            "monto_iva": 0,
            "monto_total": 0,
        }
        desglose = []

        for item in lista:
            cod = _primer_int(item, "rsmnTipoDocInteger", "dcvTipoDoc")
            n_docs = _primer_int(item, "rsmnTotDoc", "cantidad")
            exento = _primer_int(item, "rsmnMntExe", "montoExento")
            neto = _primer_int(item, "rsmnMntNeto", "montoNeto")
            iva = _primer_int(item, "rsmnMntIVA", "montoIVA")
            total = _primer_int(item, "rsmnMntTotal", "montoTotal")

            totales["total_documentos"] += n_docs
            totales["monto_exento"] += exento
            totales["monto_neto"] += neto
            totales["monto_iva"] += iva
            totales["monto_total"] += total

            desglose.append({
                "codigo_tipo_dte": cod,
                "nombre_tipo_dte": NOMBRES_TIPO_DTE.get(cod, item.get("dcvNombreTipoDoc") or f"DTE {cod}"),
                "tipo_ingreso": item.get("dcvTipoIngresoDoc") or "",
                "cantidad_documentos": n_docs,
                "monto_exento": exento,
                "monto_neto": neto,
                "monto_iva": iva,
                "monto_total": total,
            })

        return {
            "rut": f"{rut}-{dv}",
            "periodo": periodo,
            "operacion": operacion,
            "ambiente": "PRODUCCION_SII",
            "cod_respuesta": cod_resp,
            "totales": totales,
            "por_tipo_documento": desglose,
        }

    def _normalizar_detalle_sii(
        self,
        raw: dict,
        rut: str,
        dv: str,
        periodo: str,
        operacion: str,
        cod_tipo_doc: Optional[int] = None,
    ) -> Dict[str, Any]:
        cod_resp = self._validar_resp_estado(raw)
        lista = raw.get("data")
        if isinstance(lista, dict):
            lista = lista.get("data", [])
        if not isinstance(lista, list):
            lista = []

        documentos = []
        hoy = datetime.date.today()

        for d in lista:
            folio = _primer_int(d, "detNroDoc", "folio", "dcvFolio")
            cod_dte = _primer_int(d, "detTipoDoc", "tipoDoc", "dcvTipoDoc") or (cod_tipo_doc or 33)

            raw_emi = d.get("detFchDoc") or d.get("fchEmision") or d.get("dcvFchEmis")
            fch_emision = _normalizar_fecha_iso(raw_emi, periodo)
            raw_rec = d.get("detFecRecepcion") or d.get("fchRecep") or d.get("dcvFchRecep") or raw_emi
            fch_recepcion = _normalizar_fecha_iso(raw_rec, periodo)

            if "detRutDoc" in d:
                r_doc = d.get("detRutDoc")
                dv_doc = d.get("detDvDoc")
                if r_doc and dv_doc is not None and str(dv_doc).strip() != "":
                    rut_contraparte = f"{r_doc}-{dv_doc}"
                elif r_doc:
                    rut_contraparte = str(r_doc)
                else:
                    rut_contraparte = "SII-RCV-48" if cod_dte == 48 else ""
            else:
                r_c = d.get("rutContraparte", "")
                dv_c = d.get("dvContraparte", "")
                rut_contraparte = f"{r_c}-{dv_c}" if (r_c or dv_c) else ""

            razon_social = (
                d.get("detRznSoc")
                or d.get("rznSocContraparte")
                or d.get("dcvRznSoc")
                or ("Comprobantes Pago Electrónico (RCV SII)" if cod_dte == 48 else "NO ESPECIFICADA")
            )
            exento = _primer_int(d, "detMntExe", "mntExento", "montoExento")
            neto = _primer_int(d, "detMntNeto", "mntNeto", "montoNeto")
            iva = _primer_int(d, "detMntIVA", "mntIVA", "montoIVA")
            total = _primer_int(d, "detMntTotal", "mntTotal", "montoTotal")

            if d.get("detFecReclamado"):
                estado_acuse = "RECLAMADO"
            elif d.get("detFecAcuse"):
                estado_acuse = "ACEPTADO"
            else:
                estado_acuse = d.get("estadoAcuse") or d.get("dcvEstado") or "SIN_ACCION"

            doc_dict = {
                "folio": folio,
                "codigo_tipo_dte": cod_dte,
                "nombre_tipo_dte": NOMBRES_TIPO_DTE.get(cod_dte, f"DTE {cod_dte}"),
                "contraparte_rut": rut_contraparte,
                "contraparte_razon_social": razon_social,
                "fecha_emision": fch_emision,
                "fecha_recepcion_sii": fch_recepcion,
                "monto_exento": exento,
                "monto_neto": neto,
                "monto_iva": iva,
                "monto_total": total,
                "estado_acuse": estado_acuse,
            }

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
            "cod_respuesta": cod_resp,
            "cantidad_registros": len(documentos),
            "documentos": documentos,
        }

    @staticmethod
    def _calcular_semaforo_8dias(fch_recepcion_str: str, estado_acuse: str, hoy: datetime.date) -> tuple[int, str]:
        """Calcula los días restantes del plazo legal de 8 días corridos (Ley 19.983)."""
        if estado_acuse in ("ACEPTADO", "RECLAMADO", "ACD", "RCD", "RFP", "RFT"):
            return 0, f"RESUELTO_{estado_acuse}"

        try:
            solo = fch_recepcion_str.split(" ")[0].strip()
            if "/" in solo:
                partes = solo.split("/")
                if len(partes[0]) == 4:
                    fch = datetime.date(int(partes[0]), int(partes[1]), int(partes[2]))
                else:
                    fch = datetime.date(int(partes[2]), int(partes[1]), int(partes[0]))
            elif "-" in solo:
                partes = solo.split("-")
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
                {"codigo_tipo_dte": 33, "nombre_tipo_dte": "Factura Electrónica", "cantidad_documentos": 14, "monto_exento": 0, "monto_neto": 8450000, "monto_iva": 1605500, "monto_total": 10055500},
                {"codigo_tipo_dte": 34, "nombre_tipo_dte": "Factura No Afecta o Exenta Electrónica", "cantidad_documentos": 2, "monto_exento": 420000, "monto_neto": 0, "monto_iva": 0, "monto_total": 420000},
                {"codigo_tipo_dte": 61, "nombre_tipo_dte": "Nota de Crédito Electrónica", "cantidad_documentos": 1, "monto_exento": 0, "monto_neto": -250000, "monto_iva": -47500, "monto_total": -297500},
            ]
        else:
            desglose = [
                {"codigo_tipo_dte": 33, "nombre_tipo_dte": "Factura Electrónica", "cantidad_documentos": 6, "monto_exento": 0, "monto_neto": 14800000, "monto_iva": 2812000, "monto_total": 17612000},
                {"codigo_tipo_dte": 61, "nombre_tipo_dte": "Nota de Crédito Electrónica", "cantidad_documentos": 1, "monto_exento": 0, "monto_neto": -120000, "monto_iva": -22800, "monto_total": -142800},
            ]

        totales = {
            "total_documentos": sum(d["cantidad_documentos"] for d in desglose),
            "monto_exento": sum(d["monto_exento"] for d in desglose),
            "monto_neto": sum(d["monto_neto"] for d in desglose),
            "monto_iva": sum(d["monto_iva"] for d in desglose),
            "monto_total": sum(d["monto_total"] for d in desglose),
        }

        return {
            "rut": f"{rut}-{dv}",
            "periodo": periodo,
            "operacion": operacion,
            "ambiente": "SANDBOX_SIMULACION",
            "cod_respuesta": 0,
            "totales": totales,
            "por_tipo_documento": desglose,
        }

    def _generar_detalle_sandbox(self, rut: str, dv: str, periodo: str, operacion: str, cod_tipo_doc: Optional[int]) -> Dict[str, Any]:
        """Genera una nómina realista de DTEs simulados con semáforo de 8 días."""
        hoy = datetime.date.today()
        docs = []

        if operacion == "COMPRA":
            ejemplos = [
                (14205, 33, (hoy - datetime.timedelta(days=1)).isoformat(), "76.123.456-0", "DISTRIBUIDORA INDUSTRIAL SUR LTDA", 0, 1250000, 237500, 1487500, "SIN_ACCION"),
                (8931, 33, (hoy - datetime.timedelta(days=6)).isoformat(), "96.555.888-8", "SERVICIOS DE TELECOMUNICACIONES ENTEL S.A.", 0, 480000, 91200, 571200, "PENDIENTE"),
                (1104, 33, (hoy - datetime.timedelta(days=7)).isoformat(), "77.999.111-3", "MAESTRANZA Y METALURGICA CENTRAL SPA", 0, 2900000, 551000, 3451000, "SIN_ACCION"),
                (3490, 61, (hoy - datetime.timedelta(days=3)).isoformat(), "76.123.456-0", "DISTRIBUIDORA INDUSTRIAL SUR LTDA", 0, -150000, -28500, -178500, "ACEPTADO"),
            ]
        else:
            ejemplos = [
                (101, 33, (hoy - datetime.timedelta(days=2)).isoformat(), "76.888.999-6", "ILUSTRE MUNICIPALIDAD DE RANCAGUA", 0, 5400000, 1026000, 6426000, "ACEPTADO"),
                (102, 33, (hoy - datetime.timedelta(days=4)).isoformat(), "78.111.222-4", "AGRICOLA Y COMERCIAL EL ROBLE S.A.", 0, 3200000, 608000, 3808000, "PENDIENTE"),
            ]

        for folio, cod, fch, contra_rut, rzn, exento, neto, iva, tot, est in ejemplos:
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
                "monto_exento": exento,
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
            "cod_respuesta": 0,
            "cantidad_registros": len(docs),
            "documentos": docs,
        }

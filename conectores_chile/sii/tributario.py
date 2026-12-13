"""Conector tributario SII en vivo (BHE Recibidas, Estado F29 y Propuesta F29).

Reutiliza `SesionSII` (cookie `TOKEN` de `zeusr.sii.cl`) para consultar en modo solo lectura:
- Boletas de Honorarios Electrónicas Recibidas (`loa.sii.cl/cgi_IMT/TMBCOC_InformeMensualBheRec.cgi`).
- Estado de declaraciones F29 presentadas/vigentes (`www4.sii.cl/propuestaf29ui/services/data/facadeAdapterService/`).
- Propuesta F29 del período (`getDeclaracionConCondicionesYTipoPropuesta`).
"""
from __future__ import annotations

import datetime
import re
import uuid
from html.parser import HTMLParser
from typing import Any, Dict, List, Optional

from .rcv import SesionSII, limpiar_rut

URL_BHE_MENSUAL_REC = "https://loa.sii.cl/cgi_IMT/TMBCOC_InformeMensualBheRec.cgi"
URL_BHE_REFERER = "https://loa.sii.cl/cgi_IMT/TMBCOC_MenuConsultasContribRec.cgi"
URL_F29_REFERER = "https://www4.sii.cl/propuestaf29ui/"
URL_F29_ADAPTER = "https://www4.sii.cl/propuestaf29ui/services/data/facadeAdapterService"
NS_F29_ADAPTER = "cl.sii.sdi.lob.iva.propuestaf29.data.api.interfaces.FacadeAdapterService"

_ESTADOS_F29_VIGENTE_IDS = {1, 50, 67}  # VIGENTE=1, GIRO_PAGADO=50, PENDIENTE_ANULACION=67
_ESTADOS_F29_NOMBRES = {
    1: "VIGENTE",
    10: "GUARDADO_RFI_CONTRIBUYENTE",
    12: "PAGO_RECHAZADO",
    40: "GUARDADO_CONTRIBUYENTE",
    41: "DATOS_GUARDADOS",
    42: "PROCESO_PAGO_PEC",
    43: "PROCESO_PAGO_PEEL",
    44: "GUARDADO_FISCA",
    50: "GIRO_PAGADO",
    67: "PENDIENTE_ANULACION",
    70: "PAGO_INCONCLUSO",
}


class _TablaHTMLParser(HTMLParser):
    """Extrae filas y celdas de tablas HTML simples sin dependencias externas."""

    def __init__(self) -> None:
        super().__init__()
        self.filas: List[List[str]] = []
        self._en_fila = False
        self._en_celda = False
        self._celda_actual: List[str] = []
        self._fila_actual: List[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        t = tag.lower()
        if t == "tr":
            self._en_fila = True
            self._fila_actual = []
        elif t in ("td", "th") and self._en_fila:
            self._en_celda = True
            self._celda_actual = []

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in ("td", "th") and self._en_celda:
            txt = re.sub(r"\s+", " ", "".join(self._celda_actual)).strip()
            self._fila_actual.append(txt)
            self._en_celda = False
        elif t == "tr" and self._en_fila:
            if self._fila_actual:
                self.filas.append(self._fila_actual)
            self._en_fila = False

    def handle_data(self, data: str) -> None:
        if self._en_celda:
            self._celda_actual.append(data)


def _validar_anio_mes(anio: Optional[int], mes: Optional[int]) -> tuple[int, int]:
    hoy = datetime.date.today()
    a = int(anio) if anio is not None else hoy.year
    m = int(mes) if mes is not None else hoy.month
    if a < 1990 or a > 2100:
        raise ValueError(f"Año tributario inválido: {a}")
    if m < 1 or m > 12:
        raise ValueError(f"Mes tributario inválido: {m} (debe estar entre 1 y 12)")
    return a, m


def _parse_monto_cl(valor: Any) -> int:
    if valor is None:
        return 0
    if isinstance(valor, (int, float)):
        return int(round(valor))
    s = str(valor).strip()
    if not s:
        return 0
    neg = s.startswith("-")
    digs = re.sub(r"[^\d]", "", s)
    if not digs:
        return 0
    num = int(digs)
    return -num if neg else num


def _normalizar_fecha_bhe(valor: str) -> str:
    txt = (valor or "").strip().split(" ")[0]
    for sep in ("/", "-"):
        if sep in txt:
            partes = txt.split(sep)
            if len(partes) == 3 and all(p.isdigit() for p in partes):
                if len(partes[0]) == 4:
                    return f"{int(partes[0]):04d}-{int(partes[1]):02d}-{int(partes[2]):02d}"
                return f"{int(partes[2]):04d}-{int(partes[1]):02d}-{int(partes[0]):02d}"
    return txt


def _normalizar_rut_str(valor: str) -> str:
    txt = (valor or "").strip()
    if not txt:
        return ""
    try:
        cuerpo, dv = limpiar_rut(txt)
        return f"{cuerpo}-{dv}"
    except ValueError:
        return txt


def _parsear_bhe_html(html: str) -> List[Dict[str, Any]]:
    parser = _TablaHTMLParser()
    parser.feed(html)
    boletas: List[Dict[str, Any]] = []
    for celdas in parser.filas:
        if len(celdas) < 10:
            continue
        col0 = celdas[0].strip()
        if not col0 or not re.fullmatch(r"\d+", col0):
            continue
        estado = (celdas[2] or "").strip().upper() or "VIGENTE"
        boletas.append(
            {
                "numero": int(col0),
                "fecha": _normalizar_fecha_bhe(celdas[1]),
                "rut_emisor": _normalizar_rut_str(celdas[4]),
                "nombre_emisor": (celdas[5] or "").strip(),
                "monto_bruto": _parse_monto_cl(celdas[7]),
                "monto_retencion": _parse_monto_cl(celdas[8]),
                "monto_liquido": _parse_monto_cl(celdas[9]),
                "estado": estado,
            }
        )
    return boletas


class ConectorTributarioSII:
    """Cliente en vivo para BHE Recibidas, Estado F29 y Propuesta F29 del SII."""

    def __init__(self, sandbox: bool = False):
        self.sandbox = bool(sandbox)

    def _post_f29_rpc(
        self,
        sesion: SesionSII,
        operacion: str,
        data: Dict[str, Any],
    ) -> Dict[str, Any]:
        url = f"{URL_F29_ADAPTER}/{operacion}"
        body = {
            "metaData": {
                "namespace": f"{NS_F29_ADAPTER}/{operacion}",
                "conversationId": sesion.token,
                "transactionId": str(uuid.uuid4()),
                "page": None,
            },
            "data": data,
        }
        resp = sesion.client.post(url, json=body, headers={"Referer": URL_F29_REFERER})
        if resp.status_code != 200:
            raise RuntimeError(f"Error HTTP {resp.status_code} en {operacion} F29 SII: {resp.text[:200]}")
        try:
            payload = resp.json()
        except Exception as exc:
            raise RuntimeError(f"Respuesta no JSON desde {operacion} F29 SII: {resp.text[:200]}") from exc
        if not isinstance(payload, dict):
            raise RuntimeError(f"Respuesta inesperada en {operacion} F29 SII")
        meta = payload.get("metaData") or {}
        errores = meta.get("errors")
        if isinstance(errores, list) and errores:
            msg = "; ".join(str(e.get("descripcion") or e) if isinstance(e, dict) else str(e) for e in errores)
            raise RuntimeError(f"SII F29 ({operacion}) error: {msg}")
        return payload

    def consultar_bhe_recibidas(
        self,
        rut: str,
        clave: Optional[str] = None,
        anio: Optional[int] = None,
        mes: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Consulta las Boletas de Honorarios Electrónicas recibidas para un mes/año."""
        cuerpo, dv = limpiar_rut(rut)
        rut_fmt = f"{cuerpo}-{dv}"
        anio_i, mes_i = _validar_anio_mes(anio, mes)
        periodo = f"{anio_i:04d}-{mes_i:02d}"

        if self.sandbox:
            boletas = [
                {
                    "numero": 101,
                    "fecha": f"{anio_i:04d}-{mes_i:02d}-15",
                    "rut_emisor": "11111111-1",
                    "nombre_emisor": "PROFESIONAL DEMO UNO",
                    "monto_bruto": 200000,
                    "monto_retencion": 30500,
                    "monto_liquido": 169500,
                    "estado": "VIGENTE",
                }
            ]
            return {
                "rut": rut_fmt,
                "periodo": periodo,
                "anio": anio_i,
                "mes": mes_i,
                "boletas": boletas,
                "total_boletas": len(boletas),
                "total_bruto": 200000,
                "total_retencion": 30500,
                "total_liquido": 169500,
                "origen": "SANDBOX",
            }

        if not clave:
            raise ValueError(
                "Se requiere 'clave' tributaria para consultar BHE recibidas en el SII "
                "(o instanciar ConectorTributarioSII(sandbox=True))."
            )

        sesion = SesionSII()
        try:
            sesion.iniciar_sesion(rut_fmt, clave)
            resp = sesion.client.post(
                URL_BHE_MENSUAL_REC,
                data={
                    "rut_arrastre": cuerpo,
                    "dv_arrastre": dv,
                    "pagina_solicitada": "0",
                    "cbmesinformemensual": f"{mes_i:02d}",
                    "cbanoinformemensual": str(anio_i),
                    "CmdXls": "Ver_como_planilla",
                },
                headers={"Referer": URL_BHE_REFERER},
            )
            if resp.status_code != 200:
                raise RuntimeError(f"Error HTTP {resp.status_code} consultando BHE recibidas SII: {resp.text[:200]}")

            html = resp.text
            if "CAutInicio" in html or "IngresoRutClave" in html or "Clave Secreta" in html:
                raise RuntimeError("Sesión SII expirada o rechazada al consultar BHE recibidas")
            if "<table" not in html.lower() or "boleta" not in html.lower():
                raise RuntimeError("Respuesta inesperada del portal BHE del SII (sin tabla de informe)")

            boletas = _parsear_bhe_html(html)
            vigentes = [b for b in boletas if "ANUL" not in str(b.get("estado", "")).upper()]
            return {
                "rut": rut_fmt,
                "periodo": periodo,
                "anio": anio_i,
                "mes": mes_i,
                "boletas": boletas,
                "total_boletas": len(boletas),
                "total_bruto": sum(b["monto_bruto"] for b in vigentes),
                "total_retencion": sum(b["monto_retencion"] for b in vigentes),
                "total_liquido": sum(b["monto_liquido"] for b in vigentes),
                "origen": "SII",
            }
        finally:
            sesion.cerrar()

    def consultar_estado_f29(
        self,
        rut: str,
        clave: Optional[str] = None,
        anio: Optional[int] = None,
        mes: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Consulta en vivo si el F29 de un período está declarado/vigente en el SII."""
        cuerpo, dv = limpiar_rut(rut)
        rut_fmt = f"{cuerpo}-{dv}"
        anio_i, mes_i = _validar_anio_mes(anio, mes)
        periodo = f"{anio_i:04d}-{mes_i:02d}"
        periodo_aaaamm = f"{anio_i:04d}{mes_i:02d}"

        if self.sandbox:
            return {
                "rut": rut_fmt,
                "periodo": periodo,
                "declarado": False,
                "folio": None,
                "fecha_presentacion": None,
                "monto_pagado": 0,
                "estado_sii": "SANDBOX_NO_DECLARADO",
                "origen": "SANDBOX",
            }

        if not clave:
            raise ValueError(
                "Se requiere 'clave' tributaria para consultar estado F29 en el SII "
                "(o instanciar ConectorTributarioSII(sandbox=True))."
            )

        sesion = SesionSII()
        try:
            sesion.iniciar_sesion(rut_fmt, clave)
            resp_est = self._post_f29_rpc(
                sesion,
                "getDeclaracionConEstados",
                {"rut": cuerpo, "dv": dv, "formId": "2", "mes": f"{mes_i:02d}", "anno": str(anio_i)},
            )
            lista = resp_est.get("data")
            if not isinstance(lista, list):
                lista = []

            vigente = None
            ultimo_intento = None
            for item in lista:
                if not isinstance(item, dict):
                    continue
                ultimo_intento = item
                est_id = item.get("estadoDeclaracionId")
                en_neg = item.get("enNegocio", True)
                if est_id in _ESTADOS_F29_VIGENTE_IDS and en_neg:
                    vigente = item
                    break

            if vigente is not None:
                est_id = vigente.get("estadoDeclaracionId")
                folio = (
                    vigente.get("folio")
                    or vigente.get("declFolio")
                    or vigente.get("folioDeclaracion")
                    or vigente.get("nroFolio")
                )
                fecha_pres = (
                    vigente.get("fechaPresentacion")
                    or vigente.get("declFechaPresentacion")
                    or vigente.get("fechaDeclaracion")
                    or vigente.get("fechaCreacion")
                    or None
                )
                monto_raw = (
                    vigente.get("montoPagado")
                    if vigente.get("montoPagado") is not None
                    else vigente.get("totalPagar")
                    if vigente.get("totalPagar") is not None
                    else vigente.get("montoTotal")
                )
                estado_sii = str(
                    vigente.get("estadoDeclaracionDesc")
                    or vigente.get("glosaEstado")
                    or _ESTADOS_F29_NOMBRES.get(est_id, "VIGENTE")
                )
                return {
                    "rut": rut_fmt,
                    "periodo": periodo,
                    "declarado": True,
                    "folio": str(folio) if folio is not None else None,
                    "fecha_presentacion": str(fecha_pres) if fecha_pres else None,
                    "monto_pagado": _parse_monto_cl(monto_raw),
                    "estado_sii": estado_sii,
                    "origen": "SII",
                }

            resp_vig = self._post_f29_rpc(
                sesion,
                "getDeclaracionVigente",
                {"rut": cuerpo, "formId": "2", "periodo": periodo_aaaamm},
            )
            data_vig = resp_vig.get("data")
            if isinstance(data_vig, dict) and data_vig.get("existe") is True:
                folio = data_vig.get("folio") or data_vig.get("folioDeclaracion")
                fecha_pres = data_vig.get("fechaPresentacion") or data_vig.get("fechaDeclaracion")
                monto_raw = data_vig.get("montoPagado") if data_vig.get("montoPagado") is not None else data_vig.get("totalPagar")
                return {
                    "rut": rut_fmt,
                    "periodo": periodo,
                    "declarado": True,
                    "folio": str(folio) if folio is not None else None,
                    "fecha_presentacion": str(fecha_pres) if fecha_pres else None,
                    "monto_pagado": _parse_monto_cl(monto_raw),
                    "estado_sii": str(data_vig.get("estado") or "VIGENTE"),
                    "origen": "SII",
                }

            estado_sii = "NO_DECLARADO"
            if ultimo_intento is not None:
                est_id = ultimo_intento.get("estadoDeclaracionId")
                estado_sii = str(
                    ultimo_intento.get("estadoDeclaracionDesc")
                    or _ESTADOS_F29_NOMBRES.get(est_id, f"ESTADO_{est_id}")
                )

            return {
                "rut": rut_fmt,
                "periodo": periodo,
                "declarado": False,
                "folio": None,
                "fecha_presentacion": None,
                "monto_pagado": 0,
                "estado_sii": estado_sii,
                "origen": "SII",
            }
        finally:
            sesion.cerrar()

    def consultar_propuesta_f29(
        self,
        rut: str,
        clave: Optional[str] = None,
        anio: Optional[int] = None,
        mes: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Consulta la propuesta de códigos F29 calculada por el SII para un período."""
        cuerpo, dv = limpiar_rut(rut)
        rut_fmt = f"{cuerpo}-{dv}"
        anio_i, mes_i = _validar_anio_mes(anio, mes)
        periodo = f"{anio_i:04d}-{mes_i:02d}"

        if self.sandbox:
            return {
                "disponible": False,
                "rut": rut_fmt,
                "periodo": periodo,
                "motivo": "Modo sandbox explícito: la propuesta F29 requiere consulta en vivo al SII.",
                "codigos": {},
                "origen": "SANDBOX",
            }

        if not clave:
            raise ValueError(
                "Se requiere 'clave' tributaria para consultar propuesta F29 en el SII "
                "(o instanciar ConectorTributarioSII(sandbox=True))."
            )

        sesion = SesionSII()
        try:
            sesion.iniciar_sesion(rut_fmt, clave)
            resp = self._post_f29_rpc(
                sesion,
                "getDeclaracionConCondicionesYTipoPropuesta",
                {"rutContribuyente": cuerpo, "dv": dv, "formCodigo": 2, "mes": f"{mes_i:02d}", "anno": str(anio_i)},
            )
            data = resp.get("data")
            if not isinstance(data, dict):
                return {
                    "disponible": False,
                    "rut": rut_fmt,
                    "periodo": periodo,
                    "motivo": "El SII no retornó datos de propuesta para el período.",
                    "codigos": {},
                    "origen": "SII",
                }

            lista_cod = data.get("listCodPropuestos") or []
            codigos: Dict[str, Any] = {}
            for item in lista_cod:
                if isinstance(item, dict) and item.get("codigo") is not None:
                    cod = str(item["codigo"]).strip()
                    val = item.get("valor")
                    if isinstance(val, str) and re.fullmatch(r"-?\d+", val.strip()):
                        codigos[cod] = int(val.strip())
                    else:
                        codigos[cod] = val

            tipo_prop = data.get("tipopropuesta")
            if not codigos:
                calc = data.get("resultadoCalculoPP29") or {}
                motivo = (
                    calc.get("glosaError")
                    or f"SII no generó códigos propuestos para el período (tipopropuesta={tipo_prop})."
                )
                return {
                    "disponible": False,
                    "rut": rut_fmt,
                    "periodo": periodo,
                    "tipo_propuesta": tipo_prop,
                    "motivo": str(motivo),
                    "codigos": {},
                    "origen": "SII",
                }

            return {
                "disponible": True,
                "rut": rut_fmt,
                "periodo": periodo,
                "tipo_propuesta": tipo_prop,
                "codigos": codigos,
                "codigos_administrativos": [
                    {"codigo": str(x.get("codigo")), "valor": x.get("valor")}
                    for x in (data.get("listCodAdministrativos") or [])
                    if isinstance(x, dict)
                ],
                "origen": "SII",
            }
        finally:
            sesion.cerrar()

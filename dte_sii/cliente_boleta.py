"""Cliente REST de Boleta Electrónica SII (F3): envío del sobre <EnvioBOLETA> al API REST.

La boleta electrónica NO usa el DTEUpload SOAP de factura: el SII habilitó servicios REST propios
(Instructivo Emisión Boleta Electrónica). Este módulo arma y parsea ese envío reutilizando el multipart
y el flujo Semilla/Token ya certificados en `cliente_sii.py`, sin modificarlos.

Frontera de seguridad (igual que ClienteSII):
- Por defecto opera SOLO en `certificacion` (envío a `pangal.sii.cl`; token vía `maullin.sii.cl`).
- `produccion` (`rahue.sii.cl`) exige AMBOS: `ambiente="produccion"` y `SII_HABILITAR_PRODUCCION="SI_PRODUCCION"`.
- Se aborta antes de la red si se intenta enviar a producción un sobre timbrado con CAF de pruebas (<IDK>100</IDK>).

Endpoints (confirmados contra Chilkat/SII; la ruta de ENVÍO está verificada, el parseo del JSON de
respuesta es defensivo y se afinará con la primera respuesta real de Maullín en F5 supervisada):
- Envío:   POST https://{host}/recursos/v1/boleta.electronica.envio   (multipart/form-data, Cookie: TOKEN=...)
"""
from __future__ import annotations

import json
import os
import re
import ssl
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from .cliente_sii import (
    UA_SII,
    ClienteSII,
    ErrorAmbienteSII,
    ErrorClienteSII,
    construir_get_token_firmado,
    construir_multipart_dte_upload,
    separar_rut,
)
from .firma import CertFirma
from .modelos import normalizar_rut

SERVIDORES_BOLETA = {
    "certificacion": "pangal.sii.cl",
    "produccion": "rahue.sii.cl",
}

SERVIDORES_AUTH_BOLETA = {
    "certificacion": "apicert.sii.cl",
    "produccion": "api.sii.cl",
}

RUTA_ENVIO_BOLETA = "/recursos/v1/boleta.electronica.envio"
RUTA_SEMILLA_BOLETA = "/recursos/v1/boleta.electronica.semilla"
RUTA_TOKEN_BOLETA = "/recursos/v1/boleta.electronica.token"

TransporteHTTP = Callable[[str, bytes, dict[str, str], int], bytes]
TransporteGET = Callable[[str, dict[str, str], int], bytes]


@dataclass
class RespuestaEnvioBoleta:
    """Resultado del POST de envío de boleta. El SII responde JSON con trackid y estado (p.ej. 'REC')."""
    estado: str
    track_id: str
    glosa: str = ""
    rut_emisor: str = ""
    rut_envia: str = ""
    fecha_recepcion: str = ""
    http_status: int = 200
    json_bruto: str = ""
    datos: dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        # 'REC' = Envío Recibido; también se aceptan variantes afirmativas conocidas.
        return bool(self.track_id) and self.estado.upper() in ("REC", "SOK", "OK", "0", "00")


def _buscar_clave(datos: Any, claves: tuple[str, ...]) -> str:
    """Busca (case-insensitive, recursivo) la primera de `claves` en un JSON anidado y la devuelve como str."""
    objetivo = {c.lower() for c in claves}
    pila = [datos]
    while pila:
        actual = pila.pop()
        if isinstance(actual, dict):
            for k, v in actual.items():
                if isinstance(k, str) and k.lower() in objetivo and v not in (None, "", {}, []):
                    return str(v).strip()
            pila.extend(actual.values())
        elif isinstance(actual, list):
            pila.extend(actual)
    return ""


def parsear_respuesta_envio_boleta(cuerpo: bytes | str, http_status: int = 200) -> RespuestaEnvioBoleta:
    """Parsea defensivamente el JSON de respuesta del envío de boleta (nombres de campo varían según versión del SII)."""
    texto = cuerpo.decode("utf-8", "replace") if isinstance(cuerpo, bytes) else cuerpo
    try:
        datos = json.loads(texto) if texto.strip() else {}
    except json.JSONDecodeError:
        datos = {}

    return RespuestaEnvioBoleta(
        estado=_buscar_clave(datos, ("estado", "status", "codigo", "statusCode")),
        track_id=_buscar_clave(datos, ("trackid", "track_id", "trackId", "folio")),
        glosa=_buscar_clave(datos, ("descripcion", "glosa", "mensaje", "message", "detail")),
        rut_emisor=_buscar_clave(datos, ("rut_emisor", "rutEmisor", "rutCompany")),
        rut_envia=_buscar_clave(datos, ("rut_envia", "rutEnvia", "rutSender")),
        fecha_recepcion=_buscar_clave(datos, ("fecha_recepcion", "fechaRecepcion", "timestamp", "fecha")),
        http_status=http_status,
        json_bruto=texto,
        datos=datos if isinstance(datos, dict) else {},
    )


def construir_request_envio_boleta(
    ambiente: str,
    rut_sender: str,
    rut_company: str,
    envio_xml: str | bytes,
    token: str,
    nombre_archivo: str = "envio_boleta.xml",
) -> tuple[str, dict[str, str], bytes]:
    """Arma (url, headers, body) del POST de envío de boleta SIN tocar la red. Testeable 100% offline."""
    host = SERVIDORES_BOLETA[ambiente]
    url = f"https://{host}{RUTA_ENVIO_BOLETA}"
    cuerpo, content_type = construir_multipart_dte_upload(
        rut_sender=rut_sender,
        rut_company=rut_company,
        envio_xml=envio_xml,
        nombre_archivo=nombre_archivo,
    )
    headers = {
        "User-Agent": UA_SII,
        "Accept": "application/json",
        "Content-Type": content_type,
        "Cookie": f"TOKEN={token}",
    }
    return url, headers, cuerpo


class ClienteBoletaREST:
    """Cliente del API REST de Boleta Electrónica del SII (pangal/apicert certificación; rahue/api producción)."""

    def __init__(
        self,
        ambiente: Optional[str] = None,
        cert: Optional[CertFirma] = None,
        cliente_auth: Optional[ClienteSII] = None,
        transporte_http: Optional[TransporteHTTP] = None,
        transporte_get: Optional[TransporteGET] = None,
        min_intervalo_seg: float = 1.0,
    ):
        amb = (ambiente or os.environ.get("SII_AMBIENTE") or "certificacion").strip().lower()
        if amb not in SERVIDORES_BOLETA:
            raise ErrorAmbienteSII(f"Ambiente SII inválido '{amb}'. Use 'certificacion' o 'produccion'.")
        if amb == "produccion" and os.environ.get("SII_HABILITAR_PRODUCCION") != "SI_PRODUCCION":
            raise ErrorAmbienteSII(
                "Interruptor de seguridad: se intentó instanciar ClienteBoletaREST en 'produccion' "
                "(rahue.sii.cl) sin definir SII_HABILITAR_PRODUCCION='SI_PRODUCCION'."
            )
        self.ambiente = amb
        self.servidor_envio = SERVIDORES_BOLETA[amb]
        self.servidor_auth = SERVIDORES_AUTH_BOLETA[amb]
        self.cert = cert
        self._transporte = transporte_http or ClienteSII._http_post_defecto
        self._transporte_get = transporte_get or self._http_get_defecto
        self._auth = cliente_auth
        self._token_cache: str = ""

    @staticmethod
    def _http_get_defecto(url: str, headers: dict[str, str], timeout: int = 30) -> bytes:
        req = urllib.request.Request(url, headers=headers, method="GET")
        ctx = ssl.create_default_context()
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
                return resp.read()
        except urllib.error.HTTPError as e:
            cuerpo = e.read().decode("utf-8", "replace")
            raise ErrorClienteSII(f"HTTP {e.code} desde {url}: {cuerpo}") from e

    @staticmethod
    def _extraer_tag_xml(xml_texto: str, tag: str) -> str:
        m = re.search(rf"<(?:[\w-]+:)?{tag}\b[^>]*>\s*([^<]+?)\s*</(?:[\w-]+:)?{tag}>", xml_texto, flags=re.I)
        return m.group(1).strip() if m else ""

    def solicitar_semilla(self) -> str:
        """Solicita semilla REST en `apicert.sii.cl` / `api.sii.cl` (`/recursos/v1/boleta.electronica.semilla`)."""
        url = f"https://{self.servidor_auth}{RUTA_SEMILLA_BOLETA}"
        headers = {"User-Agent": UA_SII, "Accept": "application/xml"}
        bruto = self._transporte_get(url, headers, 30)
        texto = bruto.decode("utf-8", "replace")
        estado = self._extraer_tag_xml(texto, "ESTADO")
        semilla = self._extraer_tag_xml(texto, "SEMILLA")
        if estado not in ("00", "0") or not semilla:
            raise ErrorClienteSII(f"Error al solicitar semilla REST de boleta (estado={estado!r}): {texto[:300]}")
        return semilla

    def obtener_token(self, forzar_nuevo: bool = False) -> str:
        """Obtiene token REST de Boleta Electrónica vía `apicert.sii.cl` / `api.sii.cl` (o delega a `cliente_auth`)."""
        if self._auth is not None:
            return self._auth.obtener_token(forzar_nuevo=forzar_nuevo)
        if self._token_cache and not forzar_nuevo:
            return self._token_cache
        if self.cert is None:
            raise ErrorClienteSII("Se requiere `cert` (CertFirma) para obtener token REST de Boleta Electrónica.")
        semilla = self.solicitar_semilla()
        xml_get_token = construir_get_token_firmado(semilla, self.cert)
        url = f"https://{self.servidor_auth}{RUTA_TOKEN_BOLETA}"
        headers = {
            "User-Agent": UA_SII,
            "Accept": "application/xml",
            "Content-Type": "application/xml",
        }
        bruto = self._transporte(url, xml_get_token.encode("utf-8"), headers, 30)
        texto = bruto.decode("utf-8", "replace")
        estado = self._extraer_tag_xml(texto, "ESTADO")
        token = self._extraer_tag_xml(texto, "TOKEN")
        if estado not in ("00", "0") or not token:
            raise ErrorClienteSII(f"Error al obtener token REST de boleta (estado={estado!r}): {texto[:300]}")
        self._token_cache = token
        return token

    def consultar_estado_envio(
        self,
        rut_company: str,
        track_id: str,
        token: Optional[str] = None,
    ) -> dict[str, Any]:
        """Consulta el estado de un envío de boletas en `apicert.sii.cl` / `api.sii.cl`."""
        tk = token or self.obtener_token()
        rut_norm = normalizar_rut(rut_company)
        url = f"https://{self.servidor_auth}{RUTA_ENVIO_BOLETA}/{rut_norm}-{track_id}"
        headers = {
            "User-Agent": UA_SII,
            "Accept": "application/json",
            "Cookie": f"TOKEN={tk}",
        }
        bruto = self._transporte_get(url, headers, 30)
        texto = bruto.decode("utf-8", "replace")
        try:
            datos = json.loads(texto) if texto.strip() else {}
        except json.JSONDecodeError:
            datos = {"raw": texto}
        return datos if isinstance(datos, dict) else {"raw": datos}

    def enviar_envio_boleta(
        self,
        rut_sender: str,
        rut_company: str,
        envio_xml: str | bytes,
        token: Optional[str] = None,
        nombre_archivo: str = "envio_boleta.xml",
    ) -> RespuestaEnvioBoleta:
        """Envía un sobre <EnvioBOLETA> firmado al API REST del SII y retorna el trackid/estado de recepción."""
        texto_xml = envio_xml.decode("iso-8859-1") if isinstance(envio_xml, bytes) else envio_xml

        # Barrera cruzada CAF-de-pruebas vs producción (mismo criterio que el envío de factura).
        if self.ambiente == "produccion" and "<IDK>100</IDK>" in texto_xml:
            raise ErrorAmbienteSII(
                "Bloqueo de seguridad: se intentó enviar al ambiente de PRODUCCIÓN (rahue.sii.cl) "
                "una boleta timbrada con un CAF de pruebas (<IDK>100</IDK>)."
            )

        tk = token or self.obtener_token()
        url, headers, cuerpo = construir_request_envio_boleta(
            ambiente=self.ambiente,
            rut_sender=rut_sender,
            rut_company=rut_company,
            envio_xml=texto_xml,
            token=tk,
            nombre_archivo=nombre_archivo,
        )
        bruto = self._transporte(url, cuerpo, headers, 30)
        return parsear_respuesta_envio_boleta(bruto)

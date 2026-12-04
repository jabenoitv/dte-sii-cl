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
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from .cliente_sii import (
    UA_SII,
    ClienteSII,
    ErrorAmbienteSII,
    ErrorClienteSII,
    construir_multipart_dte_upload,
    separar_rut,
)
from .firma import CertFirma
from .modelos import normalizar_rut

SERVIDORES_BOLETA = {
    "certificacion": "pangal.sii.cl",
    "produccion": "rahue.sii.cl",
}

RUTA_ENVIO_BOLETA = "/recursos/v1/boleta.electronica.envio"

TransporteHTTP = Callable[[str, bytes, dict[str, str], int], bytes]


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
    """Cliente del API REST de Boleta Electrónica del SII (pangal certificación / rahue producción)."""

    def __init__(
        self,
        ambiente: Optional[str] = None,
        cert: Optional[CertFirma] = None,
        cliente_auth: Optional[ClienteSII] = None,
        transporte_http: Optional[TransporteHTTP] = None,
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
        self.cert = cert
        self._transporte = transporte_http or ClienteSII._http_post_defecto
        # El token se obtiene con el flujo Semilla/Token SOAP ya certificado (maullin/palena).
        self._auth = cliente_auth or ClienteSII(
            ambiente=amb, cert=cert, transporte_http=transporte_http, min_intervalo_seg=min_intervalo_seg
        )

    def obtener_token(self, forzar_nuevo: bool = False) -> str:
        """Delegado al flujo de autenticación SOAP ya certificado (token válido para el endpoint REST de boleta)."""
        return self._auth.obtener_token(forzar_nuevo=forzar_nuevo)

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

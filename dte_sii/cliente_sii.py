"""Cliente SII DTE (Fase F2): Autenticación (CrSeed / GetTokenFromSeed), DTEUpload, Estado y Registro Aceptación/Reclamo.

Seguridad operativa dura (Plan F2):
- Por defecto opera EXCLUSIVAMENTE en `certificacion` (`maullin.sii.cl` / `ws2.sii.cl`).
- Para usar `produccion` (`palena.sii.cl` / `ws1.sii.cl`), exige que AMBOS se cumplan:
  1. `ambiente="produccion"`
  2. Variable de entorno `SII_HABILITAR_PRODUCCION="SI_PRODUCCION"`
- Además, si se intenta subir un `<EnvioDTE>` a `produccion` cuyo `<CAF>` interno tenga `<IDK>100</IDK>` (llave de certificación SII),
  se aborta antes de tocar la red.
- Respeta las reglas de buen uso del SII (`https://www.sii.cl/sobre_el_sii/1941-4655.htm`):
  * Token reutilizado en caché por hasta 50 minutos (dura 1 hora en el SII).
  * Rate-limit mínimo de 1,0 segundo entre transacciones al SII.
"""
from __future__ import annotations

import base64
import hashlib
import html
import os
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Callable, Optional

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding
from lxml import etree

from .firma import CertFirma, _c14n_subarbol_sii, _parse_iso, _wrap64
from .modelos import normalizar_rut

SERVIDORES_DTE = {
    "certificacion": "maullin.sii.cl",
    "produccion": "palena.sii.cl",
}

URLS_RECLAMO_SOAP = {
    "certificacion": "https://ws2.sii.cl/WSREGISTRORECLAMODTECERT/registroreclamodteservice",
    "produccion": "https://ws1.sii.cl/WSREGISTRORECLAMODTE/registroreclamodteservice",
}

ESTADOS_UPLOAD_SII = {
    0: "Upload OK",
    1: "El Sender no tiene permiso para enviar",
    2: "Error en tamaño del archivo (muy grande o muy chico)",
    3: "Archivo cortado (tamaño distinto al parámetro size)",
    5: "No está autenticado (Token inválido o expirado)",
    6: "Empresa no autorizada a enviar archivos DTE",
    7: "Esquema XML inválido",
    8: "Error en la firma del documento",
    9: "Sistema bloqueado",
}

ACCIONES_RECLAMO_VALIDAS = {
    "ACD": "Acepta Contenido del Documento",
    "RCD": "Reclamo al Contenido del Documento",
    "ERM": "Otorga Recibo de Mercaderías o Servicios",
    "RFP": "Reclamo por Falta Parcial de Mercaderías",
    "RFT": "Reclamo por Falta Total de Mercaderías",
}

UA_SII = "Mozilla/4.0 (compatible; PROG 1.0; JBV-DTE/1.0)"
TOKEN_TTL_SEG = 3000  # 50 minutos (el token SII dura 60 min)


class ErrorClienteSII(RuntimeError):
    pass


class ErrorAmbienteSII(ErrorClienteSII):
    pass


@dataclass
class RespuestaUploadSII:
    status: int
    track_id: str
    rut_sender: str = ""
    rut_company: str = ""
    fecha_recepcion: str = ""
    errores: list[str] = field(default_factory=list)
    xml_bruto: str = ""

    @property
    def ok(self) -> bool:
        return self.status == 0 and bool(self.track_id)

    @property
    def glosa(self) -> str:
        return ESTADOS_UPLOAD_SII.get(self.status, f"Código de estado {self.status}")


@dataclass
class EstadoEnvioSII:
    estado: str
    glosa: str
    track_id: str = ""
    aceptados: int = 0
    informados: int = 0
    rechazados: int = 0
    reparos: int = 0
    xml_bruto: str = ""

    @property
    def ok(self) -> bool:
        return self.estado in ("EPR", "DOK", "00") and self.rechazados == 0


@dataclass
class EstadoDTESII:
    estado: str
    glosa: str
    err_code: str = ""
    num_atencion: str = ""
    xml_bruto: str = ""

    @property
    def ok(self) -> bool:
        return self.estado in ("DOK", "DNK", "00")


def separar_rut(rut: str) -> tuple[str, str]:
    norm = normalizar_rut(rut)
    cuerpo, dv = norm.split("-")
    return cuerpo, dv


def construir_get_token_firmado(semilla: str, cert: CertFirma) -> str:
    """Construye y firma el XML `<getToken>` con `<Semilla>` según Capítulo 8 de `autenticacion.pdf` del SII."""
    sem_limpia = re.sub(r"\D", "", str(semilla or ""))
    if not sem_limpia:
        raise ErrorClienteSII(f"Semilla inválida: '{semilla}'")

    sin_firma = f"<getToken><item><Semilla>{sem_limpia}</Semilla></item></getToken>"
    c14n_target = etree.tostring(etree.fromstring(sin_firma.encode("utf-8")), method="c14n")
    digest_b64 = base64.b64encode(hashlib.sha1(c14n_target).digest()).decode("ascii")

    signed_info = (
        "<SignedInfo>"
        '<CanonicalizationMethod Algorithm="http://www.w3.org/TR/2001/REC-xml-c14n-20010315"/>'
        '<SignatureMethod Algorithm="http://www.w3.org/2000/09/xmldsig#rsa-sha1"/>'
        '<Reference URI="">'
        "<Transforms>"
        '<Transform Algorithm="http://www.w3.org/2000/09/xmldsig#enveloped-signature"/>'
        "</Transforms>"
        '<DigestMethod Algorithm="http://www.w3.org/2000/09/xmldsig#sha1"/>'
        f"<DigestValue>{digest_b64}</DigestValue>"
        "</Reference>"
        "</SignedInfo>"
    )
    c14n_si = _c14n_subarbol_sii(signed_info, "SignedInfo", incluir_xsi=False)
    firma_bytes = cert.llave_privada.sign(c14n_si, padding.PKCS1v15(), hashes.SHA1())
    sig_val = base64.b64encode(firma_bytes).decode("ascii")
    mod = cert.modulus_b64().replace("\n", "")
    exp = cert.exponent_b64().replace("\n", "")
    x509 = cert.x509_der_b64().replace("\n", "")

    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        "<getToken>"
        "<item>"
        f"<Semilla>{sem_limpia}</Semilla>"
        "</item>"
        '<Signature xmlns="http://www.w3.org/2000/09/xmldsig#">'
        f"{signed_info}"
        f"<SignatureValue>{sig_val}</SignatureValue>"
        "<KeyInfo>"
        "<KeyValue>"
        "<RSAKeyValue>"
        f"<Modulus>{mod}</Modulus>"
        f"<Exponent>{exp}</Exponent>"
        "</RSAKeyValue>"
        "</KeyValue>"
        "<X509Data>"
        f"<X509Certificate>{x509}</X509Certificate>"
        "</X509Data>"
        "</KeyInfo>"
        "</Signature>"
        "</getToken>"
    )


def construir_multipart_dte_upload(
    rut_sender: str,
    rut_company: str,
    envio_xml: str | bytes,
    nombre_archivo: str = "envio_dte.xml",
    boundary: str = "7d23e2a11301c4",
) -> tuple[bytes, str]:
    """Construye el cuerpo HTTP `multipart/form-data` exacto exigido por `/cgi_dte/UPL/DTEUpload` (RFC 1867 / SII)."""
    s_cuerpo, s_dv = separar_rut(rut_sender)
    c_cuerpo, c_dv = separar_rut(rut_company)
    if isinstance(envio_xml, str):
        xml_bytes = envio_xml.encode("iso-8859-1")
    else:
        xml_bytes = envio_xml
    if not xml_bytes.lstrip().startswith(b"<?xml"):
        xml_bytes = b'<?xml version="1.0" encoding="ISO-8859-1"?>\r\n' + xml_bytes

    campos = [
        ("rutSender", s_cuerpo),
        ("dvSender", s_dv),
        ("rutCompany", c_cuerpo),
        ("dvCompany", c_dv),
    ]
    partes: list[bytes] = []
    for nombre, valor in campos:
        partes.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{nombre}"\r\n\r\n{valor}\r\n'.encode("ascii")
        )
    partes.append(
        (
            f'--{boundary}\r\n'
            f'Content-Disposition: form-data; name="archivo"; filename="{nombre_archivo}"\r\n'
            f"Content-Type: application/octet-stream\r\n\r\n"
        ).encode("ascii")
        + xml_bytes
        + f"\r\n--{boundary}--\r\n".encode("ascii")
    )
    content_type = f"multipart/form-data; boundary={boundary}"
    return b"".join(partes), content_type


class ClienteSII:
    """Cliente oficial para Web Services del SII (Maullín certificación / Palena producción) con interruptor duro."""

    def __init__(
        self,
        ambiente: Optional[str] = None,
        cert: Optional[CertFirma] = None,
        min_intervalo_seg: float = 1.0,
        transporte_http: Optional[Callable[[str, bytes, dict[str, str], int], bytes]] = None,
    ):
        amb = (ambiente or os.environ.get("SII_AMBIENTE") or "certificacion").strip().lower()
        if amb not in SERVIDORES_DTE:
            raise ErrorAmbienteSII(f"Ambiente SII inválido '{amb}'. Use 'certificacion' o 'produccion'.")
        if amb == "produccion" and os.environ.get("SII_HABILITAR_PRODUCCION") != "SI_PRODUCCION":
            raise ErrorAmbienteSII(
                "Interruptor de seguridad: se intentó instanciar ClienteSII en 'produccion' (palena.sii.cl) "
                "sin definir SII_HABILITAR_PRODUCCION='SI_PRODUCCION'."
            )
        self.ambiente = amb
        self.servidor = SERVIDORES_DTE[amb]
        self.url_reclamo = URLS_RECLAMO_SOAP[amb]
        self.cert = cert
        self.min_intervalo_seg = float(min_intervalo_seg)
        self._transporte = transporte_http or self._http_post_defecto
        self._ultimo_request_ts: float = 0.0
        self._token_cache: Optional[tuple[float, str]] = None

    def _respetar_rate_limit(self) -> None:
        if self.min_intervalo_seg <= 0:
            return
        ahora = time.monotonic()
        transcurrido = ahora - self._ultimo_request_ts
        if self._ultimo_request_ts > 0 and transcurrido < self.min_intervalo_seg:
            time.sleep(self.min_intervalo_seg - transcurrido)
        self._ultimo_request_ts = time.monotonic()

    @staticmethod
    def _http_post_defecto(url: str, data: bytes, headers: dict[str, str], timeout: int = 25) -> bytes:
        import ssl
        hdrs = dict(headers)
        hdrs.setdefault("Connection", "close")
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        ctx.maximum_version = ssl.TLSVersion.TLSv1_2
        ctx.set_ciphers("DEFAULT:@SECLEVEL=1")
        ultimo_err: Exception | None = None
        for _ in range(3):
            req = urllib.request.Request(url, data=data, headers=hdrs, method="POST")
            try:
                with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
                    return resp.read()
            except urllib.error.HTTPError as e:
                cuerpo = e.read().decode("utf-8", "replace")[:400]
                raise ErrorClienteSII(f"HTTP {e.code} desde {url}: {cuerpo}") from e
            except (urllib.error.URLError, TimeoutError, OSError) as e:
                ultimo_err = e
                time.sleep(1.0)
        raise ErrorClienteSII(f"Error de red hacia {url}: {getattr(ultimo_err, 'reason', ultimo_err)}") from ultimo_err

    def _invocar_soap_rpc(self, servicio: str, metodo: str, xml_parametros: str = "", token: str = "") -> str:
        """Invoca un servicio SOAP RPC `.jws` en `https://{servidor}.sii.cl/DTEWS/{servicio}.jws` y retorna el XML interno."""
        self._respetar_rate_limit()
        url = f"https://{self.servidor}/DTEWS/{servicio}.jws"
        ns_uri = f"https://{self.servidor}/DTEWS/{servicio}.jws"
        sobre_soap = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<SOAP-ENV:Envelope xmlns:SOAP-ENV="http://schemas.xmlsoap.org/soap/envelope/" '
            'xmlns:SOAP-ENC="http://schemas.xmlsoap.org/soap/encoding/" '
            'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
            'xmlns:xsd="http://www.w3.org/2001/XMLSchema" '
            'SOAP-ENV:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">\n'
            "<SOAP-ENV:Body>\n"
            f'<m:{metodo} xmlns:m="{ns_uri}">'
            f"{xml_parametros}"
            f"</m:{metodo}>\n"
            "</SOAP-ENV:Body>\n"
            "</SOAP-ENV:Envelope>"
        ).encode("utf-8")
        headers = {
            "Content-Type": "text/xml; charset=utf-8",
            "SOAPAction": '""',
            "User-Agent": UA_SII,
        }
        if token:
            headers["Cookie"] = f"TOKEN={token}"
        bruto = self._transporte(url, sobre_soap, headers, 25)
        raiz_soap = etree.fromstring(bruto)
        ret = raiz_soap.find(f".//{{*}}{metodo}Return")
        if ret is None or ret.text is None:
            raise ErrorClienteSII(f"Respuesta SOAP de {servicio}.{metodo} no trajo `{metodo}Return`")
        return html.unescape(ret.text.strip())

    # --------------------------------------------------------- 1. Semilla y Token

    def obtener_semilla(self) -> str:
        """Solicita una semilla aleatoria vigente (2 minutos) a `CrSeed.jws` (`getSeed`)."""
        xml_interno = self._invocar_soap_rpc("CrSeed", "getSeed")
        raiz = etree.fromstring(xml_interno.encode("utf-8"))
        estado = (raiz.findtext(".//{*}ESTADO") or raiz.findtext(".//ESTADO") or "").strip()
        semilla = (raiz.findtext(".//{*}SEMILLA") or raiz.findtext(".//SEMILLA") or "").strip()
        if estado != "00" or not semilla:
            glosa = (raiz.findtext(".//{*}GLOSA") or raiz.findtext(".//GLOSA") or "sin glosa").strip()
            raise ErrorClienteSII(f"CrSeed rechazó generar semilla (ESTADO={estado}): {glosa}")
        return semilla

    def obtener_token(self, cert: Optional[CertFirma] = None, forzar_nuevo: bool = False) -> str:
        """Obtiene el token de autenticación SII canjeando una semilla firmada; reutiliza el token en caché por 50 min."""
        ahora = time.time()
        if not forzar_nuevo and self._token_cache and (ahora - self._token_cache[0]) < TOKEN_TTL_SEG:
            return self._token_cache[1]

        firmante = cert or self.cert
        if firmante is None:
            raise ErrorClienteSII("Se requiere un certificado digital (CertFirma) para obtener token en el SII")

        semilla = self.obtener_semilla()
        psz_xml = construir_get_token_firmado(semilla, firmante)
        param = f'<pszXml xsi:type="xsd:string">{html.escape(psz_xml)}</pszXml>'
        xml_interno = self._invocar_soap_rpc("GetTokenFromSeed", "getToken", param)
        raiz = etree.fromstring(xml_interno.encode("utf-8"))
        estado = (raiz.findtext(".//{*}ESTADO") or raiz.findtext(".//ESTADO") or "").strip()
        token = (raiz.findtext(".//{*}TOKEN") or raiz.findtext(".//TOKEN") or "").strip()
        if estado != "00" or not token:
            glosa = (raiz.findtext(".//{*}GLOSA") or raiz.findtext(".//GLOSA") or "sin glosa").strip()
            raise ErrorClienteSII(f"GetTokenFromSeed rechazó autenticar (ESTADO={estado}): {glosa}")

        self._token_cache = (ahora, token)
        return token

    # --------------------------------------------------------- 2. Upload de EnvioDTE

    def enviar_envio_dte(
        self,
        rut_sender: str,
        rut_company: str,
        envio_xml: str | bytes,
        token: Optional[str] = None,
        nombre_archivo: str = "envio_dte.xml",
        *,
        permitir_rvd_post_202208: bool = False,
    ) -> RespuestaUploadSII:
        """Envía un sobre `<EnvioDTE>` firmado a `/cgi_dte/UPL/DTEUpload` y retorna el `TRACKID` de recepción."""
        texto_xml = envio_xml.decode("iso-8859-1") if isinstance(envio_xml, bytes) else envio_xml

        # Barrera de seguridad cruzada CAF vs Ambiente:
        # En el SII, <IDK>100</IDK> identifica la llave de certificación (Maullín), mientras que producción usa 300.
        if self.ambiente == "produccion" and "<IDK>100</IDK>" in texto_xml:
            raise ErrorAmbienteSII(
                "Bloqueo de seguridad: se intentó enviar al ambiente de PRODUCCIÓN (palena.sii.cl) "
                "un DTE timbrado con un CAF de pruebas (<IDK>100</IDK>)."
            )

        # Barrera preventiva Reparo SII 250 (Res. Ex. SII N° 53/2022):
        # El envío de <ConsumoFolios> (RVD de boletas) no es obligatorio desde 2022-08-01 y provoca Reparo 250.
        if "<ConsumoFolios" in texto_xml and not permitir_rvd_post_202208:
            m_fch = re.search(r"<FchInicio>\s*(\d{4}-\d{2}-\d{2})\s*</FchInicio>", texto_xml)
            if m_fch and m_fch.group(1) >= "2022-08-01":
                raise ErrorClienteSII(
                    f"Bloqueo preventivo Reparo SII 250 (Res. Ex. SII N° 53/2022): el envío de RVD "
                    f"(<ConsumoFolios>) con FchInicio={m_fch.group(1)} no es obligatorio desde 2022-08-01."
                )

        tk = token or self.obtener_token()
        cuerpo, content_type = construir_multipart_dte_upload(
            rut_sender=rut_sender,
            rut_company=rut_company,
            envio_xml=texto_xml,
            nombre_archivo=nombre_archivo,
        )
        url = f"https://{self.servidor}/cgi_dte/UPL/DTEUpload"
        headers = {
            "User-Agent": UA_SII,
            "Referer": f"https://{self.servidor}",
            "Cookie": f"TOKEN={tk}",
            "Content-Type": content_type,
        }
        self._respetar_rate_limit()
        bruto = self._transporte(url, cuerpo, headers, 30)
        xml_resp = bruto.decode("iso-8859-1", "replace")
        raiz = _parse_iso(bruto)

        status_txt = (raiz.findtext(".//STATUS") or "-1").strip()
        track_id = (raiz.findtext(".//TRACKID") or "").strip()
        errores = [el.text.strip() for el in raiz.findall(".//DETAIL/ERROR") if el.text]
        return RespuestaUploadSII(
            status=int(status_txt) if status_txt.lstrip("-").isdigit() else -1,
            track_id=track_id,
            rut_sender=(raiz.findtext(".//RUTSENDER") or "").strip(),
            rut_company=(raiz.findtext(".//RUTCOMPANY") or "").strip(),
            fecha_recepcion=(raiz.findtext(".//TIMESTAMP") or "").strip(),
            errores=errores,
            xml_bruto=xml_resp,
        )

    # --------------------------------------------------------- 3. Consulta de Estado de Envío (TrackID) y de DTE

    def consultar_estado_envio(self, rut_compania: str, track_id: str | int, token: Optional[str] = None) -> EstadoEnvioSII:
        """Consulta el estado de un envío por `TrackId` en `QueryEstUp.jws` (`getEstUp`)."""
        cuerpo, dv = separar_rut(rut_compania)
        tk = token or self.obtener_token()
        params = (
            f'<RutCompania xsi:type="xsd:string">{cuerpo}</RutCompania>'
            f'<DvCompania xsi:type="xsd:string">{dv}</DvCompania>'
            f'<TrackId xsi:type="xsd:string">{str(track_id).strip()}</TrackId>'
            f'<Token xsi:type="xsd:string">{tk}</Token>'
        )
        xml_interno = self._invocar_soap_rpc("QueryEstUp", "getEstUp", params)
        raiz = etree.fromstring(xml_interno.encode("utf-8"))
        estado = (raiz.findtext(".//{*}ESTADO") or raiz.findtext(".//ESTADO") or "").strip()
        glosa = (raiz.findtext(".//{*}GLOSA") or raiz.findtext(".//GLOSA") or "").strip()

        def _int_tag(tag: str) -> int:
            v = (raiz.findtext(f".//{{*}}{tag}") or raiz.findtext(f".//{tag}") or "0").strip()
            return int(v) if v.isdigit() else 0

        return EstadoEnvioSII(
            estado=estado,
            glosa=glosa,
            track_id=str(track_id).strip(),
            aceptados=_int_tag("ACEPTADOS"),
            informados=_int_tag("INFORMADOS"),
            rechazados=_int_tag("RECHAZADOS"),
            reparos=_int_tag("REPAROS"),
            xml_bruto=xml_interno,
        )

    def consultar_estado_dte(
        self,
        rut_consultante: str,
        rut_compania: str,
        rut_receptor: str,
        tipo_dte: int,
        folio: int,
        fecha_emision: str,  # YYYY-MM-DD o DDMMYYYY (se convierte a DDMMYYYY que exige QueryEstDte)
        monto_total: int,
        token: Optional[str] = None,
    ) -> EstadoDTESII:
        """Consulta la validez y estado de un DTE puntual en `QueryEstDte.jws` (`getEstDte`)."""
        rc_cuerpo, rc_dv = separar_rut(rut_consultante)
        co_cuerpo, co_dv = separar_rut(rut_compania)
        rr_cuerpo, rr_dv = separar_rut(rut_receptor)
        tk = token or self.obtener_token()

        f_str = fecha_emision.strip()
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", f_str):
            partes = f_str.split("-")
            f_ddmmaaaa = f"{partes[2]}{partes[1]}{partes[0]}"
        elif re.fullmatch(r"\d{8}", f_str):
            f_ddmmaaaa = f_str
        else:
            raise ErrorClienteSII(f"Fecha de emisión inválida '{fecha_emision}' (use YYYY-MM-DD o DDMMYYYY)")

        params = (
            f'<RutConsultante xsi:type="xsd:string">{rc_cuerpo}</RutConsultante>'
            f'<DvConsultante xsi:type="xsd:string">{rc_dv}</DvConsultante>'
            f'<RutCompania xsi:type="xsd:string">{co_cuerpo}</RutCompania>'
            f'<DvCompania xsi:type="xsd:string">{co_dv}</DvCompania>'
            f'<RutReceptor xsi:type="xsd:string">{rr_cuerpo}</RutReceptor>'
            f'<DvReceptor xsi:type="xsd:string">{rr_dv}</DvReceptor>'
            f'<TipoDte xsi:type="xsd:string">{int(tipo_dte)}</TipoDte>'
            f'<FolioDte xsi:type="xsd:string">{int(folio)}</FolioDte>'
            f'<FechaEmisionDte xsi:type="xsd:string">{f_ddmmaaaa}</FechaEmisionDte>'
            f'<MontoDte xsi:type="xsd:string">{int(monto_total)}</MontoDte>'
            f'<Token xsi:type="xsd:string">{tk}</Token>'
        )
        xml_interno = self._invocar_soap_rpc("QueryEstDte", "getEstDte", params)
        raiz = etree.fromstring(xml_interno.encode("utf-8"))

        def _tag(nombre: str) -> str:
            return (raiz.findtext(f".//{{*}}{nombre}") or raiz.findtext(f".//{nombre}") or "").strip()

        glosa = _tag("GLOSA")
        if not glosa:
            g_est = _tag("GLOSA_ESTADO")
            g_err = _tag("GLOSA_ERR")
            if g_est and g_err and g_err != g_est:
                glosa = f"{g_est} ({g_err})"
            else:
                glosa = g_est or g_err

        return EstadoDTESII(
            estado=_tag("ESTADO"),
            glosa=glosa,
            err_code=_tag("ERR_CODE"),
            num_atencion=_tag("NUM_ATENCION"),
            xml_bruto=xml_interno,
        )

    # --------------------------------------------------------- 4. WS Registro de Aceptación / Reclamo (8 días Ley 19.983)

    def registrar_aceptacion_reclamo(
        self,
        rut_emisor: str,
        tipo_dte: int,
        folio: int,
        accion: str,
        token: Optional[str] = None,
    ) -> dict[str, str | int]:
        """Registra ACD, RCD, ERM, RFP o RFT sobre una factura recibida (33, 34, 43) vía `RegistroReclamoDteService`."""
        acc = (accion or "").strip().upper()
        if acc not in ACCIONES_RECLAMO_VALIDAS:
            raise ErrorClienteSII(f"Acción '{accion}' inválida. Use una de: {sorted(ACCIONES_RECLAMO_VALIDAS)}")
        if int(tipo_dte) not in (33, 34, 43):
            raise ErrorClienteSII("El WS de Registro Aceptación/Reclamo SII solo aplica a tipos 33, 34 y 43")

        em_cuerpo, em_dv = separar_rut(rut_emisor)
        tk = token or self.obtener_token()
        sobre = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<soapenv:Envelope xmlns:soapenv="http://schemas.xmlsoap.org/soap/envelope/" '
            'xmlns:ws="http://ws.registroreclamodte.diii.sdi.sii.cl">\n'
            "<soapenv:Header/>\n"
            "<soapenv:Body>\n"
            "<ws:ingresarAceptacionReclamoDoc>\n"
            f"<rutEmisor>{em_cuerpo}</rutEmisor>\n"
            f"<dvEmisor>{em_dv}</dvEmisor>\n"
            f"<tipoDoc>{int(tipo_dte)}</tipoDoc>\n"
            f"<folio>{int(folio)}</folio>\n"
            f"<accionDoc>{acc}</accionDoc>\n"
            "</ws:ingresarAceptacionReclamoDoc>\n"
            "</soapenv:Body>\n"
            "</soapenv:Envelope>"
        ).encode("utf-8")
        headers = {
            "Content-Type": "text/xml; charset=utf-8",
            "SOAPAction": '""',
            "Cookie": f"TOKEN={tk}",
            "User-Agent": UA_SII,
        }
        self._respetar_rate_limit()
        bruto = self._transporte(self.url_reclamo, sobre, headers, 25)
        raiz = etree.fromstring(bruto)
        cod_txt = (raiz.findtext(".//codResp") or raiz.findtext(".//{*}codResp") or "-1").strip()
        desc = (raiz.findtext(".//descResp") or raiz.findtext(".//{*}descResp") or "").strip()
        return {
            "codResp": int(cod_txt) if cod_txt.lstrip("-").isdigit() else -1,
            "descResp": desc,
            "accion": acc,
        }

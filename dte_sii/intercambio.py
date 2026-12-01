"""Generación de documentos XML de Intercambio entre Contribuyentes Electrónicos (Etapa 3 Certificación Maullín):
1. `<RespuestaDTE version="1.0">` validado contra `RespuestaEnvioDTE_v10.xsd`:
   - Modalidad A: Acuse de Recepción de Envío (`<RecepcionEnvio>`, estados 0, 1, 2, 3, 90, 91, 99).
   - Modalidad B: Aprobación o Rechazo Comercial de DTEs (`<ResultadoDTE>`, estados 0=Aceptado OK, 1=Aceptado con Discrepancias, 2=Rechazado).
2. `<EnvioRecibos version="1.0">` validado contra `EnvioRecibos_v10.xsd` y `Recibos_v10.xsd` (Recibo de Mercaderías o Servicios Prestados Ley 19.983).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional

from .firma import CertFirma, _construir_signature_xml
from .modelos import limpiar_iso8859_1, normalizar_rut
from .ted import escapar_xml_sii

DECLARACION_LEY_19983 = (
    "El acuse de recibo que se declara en este acto, de acuerdo a lo dispuesto en la letra b) del Art. 4, "
    "y la letra c) del Art. 5 de la Ley 19.983, acredita que la entrega de mercaderias o servicio(s) prestado(s) ha(n) sido recibido(s)."
)


@dataclass
class DetalleRecepcionDTE:
    tipo_dte: int
    folio: int
    fecha_emision: str  # YYYY-MM-DD
    rut_emisor: str
    rut_receptor: str
    monto_total: int
    estado_recep_dte: int = 0  # 0: DTE Recibido OK, 1: Error Firma, 2: Error RUT Emisor, 3: Error RUT Receptor, 4: Repetido, 99: Otros
    glosa: str = "DTE Recibido OK"

    def __post_init__(self):
        self.rut_emisor = normalizar_rut(self.rut_emisor)
        self.rut_receptor = normalizar_rut(self.rut_receptor)
        self.glosa = limpiar_iso8859_1(self.glosa, 256)


@dataclass
class RecepcionEnvioDTE:
    nombre_archivo: str
    fecha_recepcion: str  # YYYY-MM-DDTHH:MM:SS
    cod_envio: int
    envio_dte_id: str = "SetDoc"
    digest: str = ""
    rut_emisor: str = ""
    rut_receptor: str = ""
    estado_recep_env: int = 0  # 0: Envio Recibido Conforme, 1: Error Schema, 2: Error Firma, 3: RUT Receptor no corresponde
    glosa: str = "Envio Recibido Conforme"
    recepciones_dte: list[DetalleRecepcionDTE] = field(default_factory=list)

    def __post_init__(self):
        self.nombre_archivo = limpiar_iso8859_1(self.nombre_archivo, 80)
        self.envio_dte_id = limpiar_iso8859_1(self.envio_dte_id, 80)
        if self.rut_emisor:
            self.rut_emisor = normalizar_rut(self.rut_emisor)
        if self.rut_receptor:
            self.rut_receptor = normalizar_rut(self.rut_receptor)
        self.glosa = limpiar_iso8859_1(self.glosa, 256)


@dataclass
class ResultadoComercialDTE:
    tipo_dte: int
    folio: int
    fecha_emision: str  # YYYY-MM-DD
    rut_emisor: str
    rut_receptor: str
    monto_total: int
    cod_envio: int = 1
    estado_dte: int = 0  # 0: DTE Aceptado OK, 1: Aceptado con Discrepancias, 2: DTE Rechazado
    glosa: str = "DTE Aceptado OK"
    cod_rechazo: Optional[int] = None

    def __post_init__(self):
        self.rut_emisor = normalizar_rut(self.rut_emisor)
        self.rut_receptor = normalizar_rut(self.rut_receptor)
        self.glosa = limpiar_iso8859_1(self.glosa, 256)


@dataclass
class ReciboMercaderiaDTE:
    tipo_doc: int
    folio: int
    fecha_emision: str  # YYYY-MM-DD
    rut_emisor: str
    rut_receptor: str
    monto_total: int
    recinto: str
    rut_firma: str
    timestamp_firma: Optional[str] = None
    doc_recibo_id: Optional[str] = None

    def __post_init__(self):
        self.rut_emisor = normalizar_rut(self.rut_emisor)
        self.rut_receptor = normalizar_rut(self.rut_receptor)
        self.rut_firma = normalizar_rut(self.rut_firma)
        self.recinto = limpiar_iso8859_1(self.recinto, 80)
        if not self.doc_recibo_id:
            self.doc_recibo_id = f"Recibo_T{int(self.tipo_doc)}_F{int(self.folio)}"


def construir_respuesta_envio(
    rut_responde: str,
    rut_recibe: str,
    id_respuesta: int = 1,
    recepciones_envio: Optional[list[RecepcionEnvioDTE]] = None,
    resultados_dte: Optional[list[ResultadoComercialDTE]] = None,
    nombre_contacto: str = "",
    fono_contacto: str = "",
    mail_contacto: str = "",
    cert: Optional[CertFirma] = None,
    timestamp_firma: Optional[str] = None,
) -> str:
    """Construye y firma `<RespuestaDTE version="1.0">` validado contra `RespuestaEnvioDTE_v10.xsd`.

    Nota: Por regla del esquema SII (`<xs:choice>`), `<RecepcionEnvio>` y `<ResultadoDTE>` son mutuamente excluyentes.
    """
    if bool(recepciones_envio) == bool(resultados_dte):
        raise ValueError("RespuestaDTE debe incluir `recepciones_envio` O `resultados_dte` (mutuamente excluyentes)")

    r_resp = normalizar_rut(rut_responde)
    r_rec = normalizar_rut(rut_recibe)
    tms = timestamp_firma or datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
    nro_detalles = len(recepciones_envio) if recepciones_envio else len(resultados_dte or [])

    lineas: list[str] = [
        '<?xml version="1.0" encoding="ISO-8859-1"?>',
        '<RespuestaDTE xmlns="http://www.sii.cl/SiiDte" '
        'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
        'xsi:schemaLocation="http://www.sii.cl/SiiDte RespuestaEnvioDTE_v10.xsd" '
        'version="1.0">',
        '<Resultado ID="ResultadoEnvio">',
        '<Caratula version="1.0">',
        f"<RutResponde>{r_resp}</RutResponde>",
        f"<RutRecibe>{r_rec}</RutRecibe>",
        f"<IdRespuesta>{int(id_respuesta)}</IdRespuesta>",
        f"<NroDetalles>{nro_detalles}</NroDetalles>",
    ]
    if nombre_contacto:
        lineas.append(f"<NmbContacto>{escapar_xml_sii(nombre_contacto, 40)}</NmbContacto>")
    if fono_contacto:
        lineas.append(f"<FonoContacto>{escapar_xml_sii(fono_contacto, 40)}</FonoContacto>")
    if mail_contacto:
        lineas.append(f"<MailContacto>{escapar_xml_sii(mail_contacto, 80)}</MailContacto>")
    lineas.append(f"<TmstFirmaResp>{tms}</TmstFirmaResp>")
    lineas.append("</Caratula>")

    if recepciones_envio:
        for rec in recepciones_envio:
            lineas.append("<RecepcionEnvio>")
            lineas.append(f"<NmbEnvio>{escapar_xml_sii(rec.nombre_archivo, 80)}</NmbEnvio>")
            lineas.append(f"<FchRecep>{rec.fecha_recepcion}</FchRecep>")
            lineas.append(f"<CodEnvio>{int(rec.cod_envio)}</CodEnvio>")
            lineas.append(f"<EnvioDTEID>{escapar_xml_sii(rec.envio_dte_id, 80)}</EnvioDTEID>")
            if rec.digest:
                lineas.append(f"<Digest>{rec.digest}</Digest>")
            if rec.rut_emisor:
                lineas.append(f"<RutEmisor>{rec.rut_emisor}</RutEmisor>")
            if rec.rut_receptor:
                lineas.append(f"<RutReceptor>{rec.rut_receptor}</RutReceptor>")
            lineas.append(f"<EstadoRecepEnv>{int(rec.estado_recep_env)}</EstadoRecepEnv>")
            lineas.append(f"<RecepEnvGlosa>{escapar_xml_sii(rec.glosa, 256)}</RecepEnvGlosa>")
            if rec.recepciones_dte:
                lineas.append(f"<NroDTE>{len(rec.recepciones_dte)}</NroDTE>")
                for d in rec.recepciones_dte:
                    lineas.append("<RecepcionDTE>")
                    lineas.append(f"<TipoDTE>{int(d.tipo_dte)}</TipoDTE>")
                    lineas.append(f"<Folio>{int(d.folio)}</Folio>")
                    lineas.append(f"<FchEmis>{d.fecha_emision}</FchEmis>")
                    lineas.append(f"<RUTEmisor>{d.rut_emisor}</RUTEmisor>")
                    lineas.append(f"<RUTRecep>{d.rut_receptor}</RUTRecep>")
                    lineas.append(f"<MntTotal>{int(d.monto_total)}</MntTotal>")
                    lineas.append(f"<EstadoRecepDTE>{int(d.estado_recep_dte)}</EstadoRecepDTE>")
                    lineas.append(f"<RecepDTEGlosa>{escapar_xml_sii(d.glosa, 256)}</RecepDTEGlosa>")
                    lineas.append("</RecepcionDTE>")
            lineas.append("</RecepcionEnvio>")
    else:
        for res in resultados_dte or []:
            lineas.append("<ResultadoDTE>")
            lineas.append(f"<TipoDTE>{int(res.tipo_dte)}</TipoDTE>")
            lineas.append(f"<Folio>{int(res.folio)}</Folio>")
            lineas.append(f"<FchEmis>{res.fecha_emision}</FchEmis>")
            lineas.append(f"<RUTEmisor>{res.rut_emisor}</RUTEmisor>")
            lineas.append(f"<RUTRecep>{res.rut_receptor}</RUTRecep>")
            lineas.append(f"<MntTotal>{int(res.monto_total)}</MntTotal>")
            lineas.append(f"<CodEnvio>{int(res.cod_envio)}</CodEnvio>")
            lineas.append(f"<EstadoDTE>{int(res.estado_dte)}</EstadoDTE>")
            lineas.append(f"<EstadoDTEGlosa>{escapar_xml_sii(res.glosa, 256)}</EstadoDTEGlosa>")
            if res.cod_rechazo is not None:
                lineas.append(f"<CodRchDsc>{int(res.cod_rechazo)}</CodRchDsc>")
            lineas.append("</ResultadoDTE>")

    lineas.append("</Resultado>")
    lineas.append("</RespuestaDTE>")
    xml_sin_firma = "\n".join(lineas)

    if cert is not None:
        ini = xml_sin_firma.index("<Resultado ")
        fin = xml_sin_firma.index("</Resultado>") + len("</Resultado>")
        frag_resultado = xml_sin_firma[ini:fin]
        sig = _construir_signature_xml(frag_resultado, "Resultado", "ResultadoEnvio", cert, incluir_xmlns_xsi=True)
        idx_cierre = xml_sin_firma.rfind("</RespuestaDTE>")
        return xml_sin_firma[:idx_cierre] + sig + "</RespuestaDTE>"
    return xml_sin_firma


def construir_envio_recibos(
    rut_responde: str,
    rut_recibe: str,
    recibos: list[ReciboMercaderiaDTE],
    nombre_contacto: str = "",
    fono_contacto: str = "",
    mail_contacto: str = "",
    cert: Optional[CertFirma] = None,
    timestamp_firma: Optional[str] = None,
) -> str:
    """Construye y firma `<EnvioRecibos version="1.0">` validado contra `EnvioRecibos_v10.xsd` (Ley 19.983)."""
    if not recibos:
        raise ValueError("EnvioRecibos requiere al menos un ReciboMercaderiaDTE")

    r_resp = normalizar_rut(rut_responde)
    r_rec = normalizar_rut(rut_recibe)
    tms = timestamp_firma or datetime.now().strftime("%Y-%m-%dT%H:%M:%S")

    recibos_xml: list[str] = []
    for r in recibos:
        tms_rec = r.timestamp_firma or tms
        doc_recibo = (
            f'<DocumentoRecibo ID="{r.doc_recibo_id}">\n'
            f"<TipoDoc>{int(r.tipo_doc)}</TipoDoc>\n"
            f"<Folio>{int(r.folio)}</Folio>\n"
            f"<FchEmis>{r.fecha_emision}</FchEmis>\n"
            f"<RUTEmisor>{r.rut_emisor}</RUTEmisor>\n"
            f"<RUTRecep>{r.rut_receptor}</RUTRecep>\n"
            f"<MntTotal>{int(r.monto_total)}</MntTotal>\n"
            f"<Recinto>{escapar_xml_sii(r.recinto, 80)}</Recinto>\n"
            f"<RutFirma>{r.rut_firma}</RutFirma>\n"
            f"<Declaracion>{DECLARACION_LEY_19983}</Declaracion>\n"
            f"<TmstFirmaRecibo>{tms_rec}</TmstFirmaRecibo>\n"
            "</DocumentoRecibo>"
        )
        if cert is not None:
            sig_rec = _construir_signature_xml(doc_recibo, "DocumentoRecibo", r.doc_recibo_id or "Recibo1", cert, incluir_xmlns_xsi=False)
            recibos_xml.append(f'<Recibo version="1.0">\n{doc_recibo}\n{sig_rec}\n</Recibo>')
        else:
            recibos_xml.append(f'<Recibo version="1.0">\n{doc_recibo}\n</Recibo>')

    lineas: list[str] = [
        '<?xml version="1.0" encoding="ISO-8859-1"?>',
        '<EnvioRecibos xmlns="http://www.sii.cl/SiiDte" '
        'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
        'xsi:schemaLocation="http://www.sii.cl/SiiDte EnvioRecibos_v10.xsd" '
        'version="1.0">',
        '<SetRecibos ID="SetDteRecibidos">',
        '<Caratula version="1.0">',
        f"<RutResponde>{r_resp}</RutResponde>",
        f"<RutRecibe>{r_rec}</RutRecibe>",
    ]
    if nombre_contacto:
        lineas.append(f"<NmbContacto>{escapar_xml_sii(nombre_contacto, 40)}</NmbContacto>")
    if fono_contacto:
        lineas.append(f"<FonoContacto>{escapar_xml_sii(fono_contacto, 40)}</FonoContacto>")
    if mail_contacto:
        lineas.append(f"<MailContacto>{escapar_xml_sii(mail_contacto, 80)}</MailContacto>")
    lineas.append(f"<TmstFirmaEnv>{tms}</TmstFirmaEnv>")
    lineas.append("</Caratula>")
    lineas.extend(recibos_xml)
    lineas.append("</SetRecibos>")
    lineas.append("</EnvioRecibos>")

    xml_sin_firma = "\n".join(lineas)
    if cert is not None:
        ini = xml_sin_firma.index("<SetRecibos ")
        fin = xml_sin_firma.index("</SetRecibos>") + len("</SetRecibos>")
        frag_set = xml_sin_firma[ini:fin]
        sig_set = _construir_signature_xml(frag_set, "SetRecibos", "SetDteRecibidos", cert, incluir_xmlns_xsi=True)
        idx_cierre = xml_sin_firma.rfind("</EnvioRecibos>")
        return xml_sin_firma[:idx_cierre] + sig_set + "</EnvioRecibos>"
    return xml_sin_firma

"""Boleta Electrónica SII (tipos 39 afecta y 41 exenta): modelos, <DTE> con <TED> firmado y sobre <EnvioBOLETA>.

Reutiliza el motor ya certificado de factura (TED, firma XMLDSig, Emisor e ItemDetalle) sin tocarlo.
Diferencias clave con el DTE 33/34 (resueltas aquí a partir de EnvioBOLETA_v11.xsd):
- Sobre <EnvioBOLETA> (no <EnvioDTE>); XSD EnvioBOLETA_v11.xsd; envío por API REST (fuera de F1).
- Encabezado/IdDoc exige <IndServicio> (1..4).
- <Emisor> usa <RznSocEmisor>/<GiroEmisor> y no lleva <Acteco> ni <Telefono>.
- <Receptor> puede ser consumidor final (RUT 66666666-6); todo opcional salvo <RUTRecep>.
- Montos de línea son BRUTOS (IVA incluido); <Totales> desglosa Neto/IVA pero NO lleva <TasaIVA>.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Optional

from .caf import CAFInfo
from .firma import CertFirma, _construir_signature_xml, firmar_dte_xml
from .modelos import (
    EmisorDTE,
    ErrorValidacionDTE,
    ItemDetalle,
    TASA_IVA_POR_DEFECTO,
    limpiar_iso8859_1,
    normalizar_rut,
)
from .ted import construir_ted_xml, escapar_xml_sii
from .xml_dte import ErrorDTE, _fmt_dec

TIPOS_BOLETA_VALIDOS = {
    39: "BOLETA ELECTRÓNICA",
    41: "BOLETA EXENTA ELECTRÓNICA",
}

# <IndServicio> (IdDoc): 1 serv. periódicos, 2 serv. periódicos domiciliarios, 3 ventas y servicios, 4 espectáculos por terceros.
IND_SERVICIO_VALIDOS = {1, 2, 3, 4}

# RUT genérico de "consumidor final" para boletas sin receptor identificado.
RUT_CONSUMIDOR_FINAL = "66666666-6"


@dataclass
class ReceptorBoleta:
    """Receptor de boleta: solo <RUTRecep> es obligatorio; por defecto consumidor final (66666666-6)."""
    rut: str = RUT_CONSUMIDOR_FINAL
    razon_social: str = ""
    direccion: str = ""
    comuna: str = ""
    ciudad: str = ""
    contacto: str = ""
    correo: str = ""

    def __post_init__(self):
        self.rut = normalizar_rut(self.rut)
        self.razon_social = limpiar_iso8859_1(self.razon_social, 100)
        self.direccion = limpiar_iso8859_1(self.direccion, 70)
        self.comuna = limpiar_iso8859_1(self.comuna, 20)
        self.ciudad = limpiar_iso8859_1(self.ciudad, 20)
        self.contacto = limpiar_iso8859_1(self.contacto, 80)
        self.correo = limpiar_iso8859_1(self.correo, 80)


@dataclass
class ReferenciaBoleta:
    """Referencia de boleta (<Referencia> en EnvioBOLETA_v11.xsd, p.ej. SET / CASO-1 en certificación SII)."""
    cod_ref: str = ""       # max 18 (p.ej. 'SET')
    razon_ref: str = ""     # max 90 (p.ej. 'CASO-1')
    tpo_doc_ref: str = ""   # max 3
    folio_ref: str = ""     # max 18
    cod_vndor: str = ""     # max 8
    cod_caja: str = ""      # max 8

    def __post_init__(self):
        self.cod_ref = limpiar_iso8859_1(self.cod_ref, 18)
        self.razon_ref = limpiar_iso8859_1(self.razon_ref, 90)
        self.tpo_doc_ref = limpiar_iso8859_1(self.tpo_doc_ref, 3)
        self.folio_ref = limpiar_iso8859_1(self.folio_ref, 18)
        self.cod_vndor = limpiar_iso8859_1(self.cod_vndor, 8)
        self.cod_caja = limpiar_iso8859_1(self.cod_caja, 8)


@dataclass
class BoletaElectronica:
    """Boleta Electrónica (39) o Boleta Exenta Electrónica (41) con montos de línea BRUTOS (IVA incluido)."""
    tipo_dte: int
    folio: int
    fecha_emision: str  # YYYY-MM-DD
    emisor: EmisorDTE
    items: list[ItemDetalle]
    receptor: ReceptorBoleta = field(default_factory=ReceptorBoleta)
    ind_servicio: int = 3
    periodo_desde: str = ""   # YYYY-MM-DD (servicios periódicos)
    periodo_hasta: str = ""   # YYYY-MM-DD
    medio_pago: Optional[int] = None  # 1..5
    tasa_iva: float = TASA_IVA_POR_DEFECTO
    referencias: list[ReferenciaBoleta] = field(default_factory=list)

    def __post_init__(self):
        self.tipo_dte = int(self.tipo_dte)
        if self.tipo_dte not in TIPOS_BOLETA_VALIDOS:
            raise ErrorValidacionDTE(
                f"TipoDTE {self.tipo_dte} no es boleta (válidos: {sorted(TIPOS_BOLETA_VALIDOS)})"
            )
        self.folio = int(self.folio)
        if self.folio <= 0:
            raise ErrorValidacionDTE(f"Folio inválido: {self.folio}")
        date.fromisoformat(self.fecha_emision)
        if not self.items or not (1 <= len(self.items) <= 1000):
            raise ErrorValidacionDTE("Una boleta debe tener entre 1 y 1000 líneas de detalle")
        self.ind_servicio = int(self.ind_servicio)
        if self.ind_servicio not in IND_SERVICIO_VALIDOS:
            raise ErrorValidacionDTE(
                f"IndServicio {self.ind_servicio} inválido (válidos: {sorted(IND_SERVICIO_VALIDOS)})"
            )
        for campo in (self.periodo_desde, self.periodo_hasta):
            if campo:
                date.fromisoformat(campo)
        if self.medio_pago is not None and int(self.medio_pago) not in range(1, 6):
            raise ErrorValidacionDTE("MedioPago debe estar entre 1 y 5")

    def _item_es_exento(self, item: ItemDetalle) -> bool:
        """En boleta exenta (41) todas las líneas son exentas; en la afecta (39) manda el flag del ítem."""
        return self.tipo_dte == 41 or item.exento

    def calcular_totales(self) -> dict[str, int | float]:
        """Desglosa Neto/IVA/Exento a partir de montos BRUTOS de línea. No usa TasaIVA en el XML (regla boleta)."""
        afecto_bruto = sum(int(it.monto_item or 0) for it in self.items if not self._item_es_exento(it))
        exento = sum(int(it.monto_item or 0) for it in self.items if self._item_es_exento(it))

        if afecto_bruto > 0:
            neto = int(round(afecto_bruto / (1 + self.tasa_iva / 100.0)))
            iva = afecto_bruto - neto  # garantiza Neto + IVA == bruto afecto (tie-out exacto del MntTotal)
        else:
            neto = 0
            iva = 0

        total = neto + iva + exento
        return {
            "MntNeto": neto,
            "MntExe": exento,
            "IVA": iva,
            "MntTotal": total,
        }


def construir_boleta(
    boleta: BoletaElectronica,
    caf: CAFInfo,
    cert: Optional[CertFirma] = None,
    timestamp_firma: Optional[str] = None,
    permitir_caf_vencido: bool = False,
) -> str:
    """Construye el XML <DTE version="1.0"> de una boleta con <TED> y (si se pasa cert) firma XMLDSig del <Documento>."""
    tms = timestamp_firma or datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
    doc_id = f"F{boleta.folio}T{boleta.tipo_dte}"
    tot = boleta.calcular_totales()

    lineas: list[str] = []
    lineas.append('<DTE version="1.0">')
    lineas.append(f'<Documento ID="{doc_id}">')

    # 1. Encabezado -> IdDoc
    lineas.append("<Encabezado>")
    lineas.append("<IdDoc>")
    lineas.append(f"<TipoDTE>{boleta.tipo_dte}</TipoDTE>")
    lineas.append(f"<Folio>{boleta.folio}</Folio>")
    lineas.append(f"<FchEmis>{boleta.fecha_emision}</FchEmis>")
    lineas.append(f"<IndServicio>{boleta.ind_servicio}</IndServicio>")
    if boleta.periodo_desde:
        lineas.append(f"<PeriodoDesde>{boleta.periodo_desde}</PeriodoDesde>")
    if boleta.periodo_hasta:
        lineas.append(f"<PeriodoHasta>{boleta.periodo_hasta}</PeriodoHasta>")
    if boleta.medio_pago is not None:
        lineas.append(f"<MedioPago>{int(boleta.medio_pago)}</MedioPago>")
    lineas.append("</IdDoc>")

    # 2. Encabezado -> Emisor (sin Acteco ni Telefono; usa RznSocEmisor/GiroEmisor)
    em = boleta.emisor
    lineas.append("<Emisor>")
    lineas.append(f"<RUTEmisor>{em.rut}</RUTEmisor>")
    lineas.append(f"<RznSocEmisor>{escapar_xml_sii(em.razon_social, 100)}</RznSocEmisor>")
    lineas.append(f"<GiroEmisor>{escapar_xml_sii(em.giro, 80)}</GiroEmisor>")
    if em.cdg_sii_sucur:
        lineas.append(f"<CdgSIISucur>{int(em.cdg_sii_sucur)}</CdgSIISucur>")
    if em.direccion_origen:
        lineas.append(f"<DirOrigen>{escapar_xml_sii(em.direccion_origen, 70)}</DirOrigen>")
    if em.comuna_origen:
        lineas.append(f"<CmnaOrigen>{escapar_xml_sii(em.comuna_origen, 20)}</CmnaOrigen>")
    if em.ciudad_origen:
        lineas.append(f"<CiudadOrigen>{escapar_xml_sii(em.ciudad_origen, 20)}</CiudadOrigen>")
    lineas.append("</Emisor>")

    # 3. Encabezado -> Receptor (todo opcional salvo RUTRecep; consumidor final = 66666666-6)
    rc = boleta.receptor
    lineas.append("<Receptor>")
    lineas.append(f"<RUTRecep>{rc.rut}</RUTRecep>")
    if rc.razon_social:
        lineas.append(f"<RznSocRecep>{escapar_xml_sii(rc.razon_social, 100)}</RznSocRecep>")
    if rc.contacto:
        lineas.append(f"<Contacto>{escapar_xml_sii(rc.contacto, 80)}</Contacto>")
    if rc.correo:
        lineas.append(f"<CorreoRecep>{escapar_xml_sii(rc.correo, 80)}</CorreoRecep>")
    if rc.direccion:
        lineas.append(f"<DirRecep>{escapar_xml_sii(rc.direccion, 70)}</DirRecep>")
    if rc.comuna:
        lineas.append(f"<CmnaRecep>{escapar_xml_sii(rc.comuna, 20)}</CmnaRecep>")
    if rc.ciudad:
        lineas.append(f"<CiudadRecep>{escapar_xml_sii(rc.ciudad, 20)}</CiudadRecep>")
    lineas.append("</Receptor>")

    # 4. Encabezado -> Totales (sin TasaIVA; Neto/IVA solo si hay monto afecto)
    lineas.append("<Totales>")
    if tot["MntNeto"] > 0:
        lineas.append(f"<MntNeto>{int(tot['MntNeto'])}</MntNeto>")
    if tot["MntExe"] > 0:
        lineas.append(f"<MntExe>{int(tot['MntExe'])}</MntExe>")
    if tot["IVA"] > 0:
        lineas.append(f"<IVA>{int(tot['IVA'])}</IVA>")
    lineas.append(f"<MntTotal>{int(tot['MntTotal'])}</MntTotal>")
    lineas.append("</Totales>")
    lineas.append("</Encabezado>")

    # 5. Detalle (1..1000) — montos BRUTOS
    for idx, it in enumerate(boleta.items, 1):
        lineas.append("<Detalle>")
        lineas.append(f"<NroLinDet>{idx}</NroLinDet>")
        if it.codigo_tipo and it.codigo_valor:
            lineas.append("<CdgItem>")
            lineas.append(f"<TpoCodigo>{escapar_xml_sii(it.codigo_tipo, 10)}</TpoCodigo>")
            lineas.append(f"<VlrCodigo>{escapar_xml_sii(it.codigo_valor, 35)}</VlrCodigo>")
            lineas.append("</CdgItem>")
        if boleta.tipo_dte == 39 and it.exento:
            lineas.append("<IndExe>1</IndExe>")
        lineas.append(f"<NmbItem>{escapar_xml_sii(it.nombre, 80)}</NmbItem>")
        if it.descripcion:
            lineas.append(f"<DscItem>{escapar_xml_sii(it.descripcion, 1000)}</DscItem>")
        if it.cantidad > 0:
            lineas.append(f"<QtyItem>{_fmt_dec(it.cantidad)}</QtyItem>")
        if it.unidad:
            lineas.append(f"<UnmdItem>{escapar_xml_sii(it.unidad, 4)}</UnmdItem>")
        if it.precio_unitario > 0:
            lineas.append(f"<PrcItem>{_fmt_dec(it.precio_unitario)}</PrcItem>")
        if it.descuento_pct > 0:
            lineas.append(f"<DescuentoPct>{_fmt_dec(it.descuento_pct)}</DescuentoPct>")
        if it.descuento_monto > 0:
            lineas.append(f"<DescuentoMonto>{int(it.descuento_monto)}</DescuentoMonto>")
        lineas.append(f"<MontoItem>{int(it.monto_item or 0)}</MontoItem>")
        lineas.append("</Detalle>")

    # 5b. Referencia (0..40) — obligatorio en certificación SII (<CodRef>SET</CodRef>, <RazonRef>CASO-1</RazonRef>)
    for idx_ref, ref in enumerate(boleta.referencias, 1):
        lineas.append("<Referencia>")
        lineas.append(f"<NroLinRef>{idx_ref}</NroLinRef>")
        if ref.tpo_doc_ref:
            lineas.append(f"<TpoDocRef>{escapar_xml_sii(ref.tpo_doc_ref, 3)}</TpoDocRef>")
        if ref.folio_ref:
            lineas.append(f"<FolioRef>{escapar_xml_sii(ref.folio_ref, 18)}</FolioRef>")
        if ref.cod_ref:
            lineas.append(f"<CodRef>{escapar_xml_sii(ref.cod_ref, 18)}</CodRef>")
        if ref.razon_ref:
            lineas.append(f"<RazonRef>{escapar_xml_sii(ref.razon_ref, 90)}</RazonRef>")
        if ref.cod_vndor:
            lineas.append(f"<CodVndor>{escapar_xml_sii(ref.cod_vndor, 8)}</CodVndor>")
        if ref.cod_caja:
            lineas.append(f"<CodCaja>{escapar_xml_sii(ref.cod_caja, 8)}</CodCaja>")
        lineas.append("</Referencia>")

    # 6. TED y TmstFirma (el TED reutiliza el motor de factura: DD/RE/TD/F/FE/RR/RSR/MNT/IT1/CAF/TSTED)
    ted_xml = construir_ted_xml(boleta, caf, timestamp_ted=tms, permitir_caf_vencido=permitir_caf_vencido)
    lineas.append(ted_xml)
    lineas.append(f"<TmstFirma>{tms}</TmstFirma>")
    lineas.append("</Documento>")
    lineas.append("</DTE>")

    xml_boleta = "\n".join(lineas)
    if cert is not None:
        xml_boleta = firmar_dte_xml(xml_boleta, cert)
    return xml_boleta


def firmar_envio_boleta_xml(envio_xml_sin_firma: str, cert: CertFirma) -> str:
    """Firma un <EnvioBOLETA version="1.0"> sobre su hijo <SetDTE ID="...">, igual que el sobre de factura."""
    import re

    envio_str = envio_xml_sin_firma.strip()
    m_set = re.search(r"(<SetDTE\b[^>]*>.*?</SetDTE>)", envio_str, flags=re.S)
    if not m_set:
        raise ErrorDTE("El XML <EnvioBOLETA> no contiene un bloque <SetDTE>...</SetDTE>")
    set_frag = m_set.group(1)
    m_id = re.search(r'\bID="([^"]+)"', set_frag[:120])
    set_id = m_id.group(1) if m_id else "SetDoc"

    tiene_xsi = "http://www.w3.org/2001/XMLSchema-instance" in envio_str[:300]
    sig_xml = _construir_signature_xml(set_frag, "SetDTE", set_id, cert, incluir_xmlns_xsi=tiene_xsi)
    idx_cierre = envio_str.rfind("</EnvioBOLETA>")
    if idx_cierre < 0:
        raise ErrorDTE("El XML no cierra con </EnvioBOLETA>")
    return envio_str[:idx_cierre] + sig_xml + "</EnvioBOLETA>"


def construir_envio_boleta(
    boletas_xml: list[str],
    rut_emisor: str,
    rut_envia: str,
    rut_receptor: str = "60803000-K",
    fch_resol: str = "2026-11-18",
    nro_resol: int = 0,
    cert: Optional[CertFirma] = None,
    timestamp_firma_env: Optional[str] = None,
) -> str:
    """Empaqueta 1..500 <DTE> de boleta en un sobre <EnvioBOLETA version="1.0"> firmado para el API REST del SII."""
    import re
    from lxml import etree

    if not boletas_xml:
        raise ErrorDTE("construir_envio_boleta requiere al menos una boleta")
    rut_emisor, rut_envia, rut_receptor = (normalizar_rut(r) for r in (rut_emisor, rut_envia, rut_receptor))
    tms_env = timestamp_firma_env or datetime.now().strftime("%Y-%m-%dT%H:%M:%S")

    conteo: dict[int, int] = {}
    dtes_limpios: list[str] = []
    parser_iso = etree.XMLParser(encoding="iso-8859-1")
    for raw_dte in boletas_xml:
        s = raw_dte.strip()
        if s.startswith("<?xml"):
            s = s.split("?>", 1)[1].strip()
        # Cada <DTE> conserva su propio xmlns="http://www.sii.cl/SiiDte": el SII revalida la firma de cada boleta
        # como documento independiente (mismo criterio que EnvioDTE; evita rechazo "Firma DTE Incorrecta").
        if s.startswith('<DTE version="1.0">'):
            s = s.replace('<DTE version="1.0">', '<DTE xmlns="http://www.sii.cl/SiiDte" version="1.0">', 1)
        el = etree.fromstring(s.encode("iso-8859-1"), parser=parser_iso)
        td = int(el.findtext(".//{http://www.sii.cl/SiiDte}TipoDTE") or 0)
        conteo[td] = conteo.get(td, 0) + 1
        dtes_limpios.append(s)

    # La carátula de boleta admite 1..2 SubTotDTE (tipos 39 y 41).
    subtotales = "\n".join(
        f"<SubTotDTE>\n<TpoDTE>{td}</TpoDTE>\n<NroDTE>{cant}</NroDTE>\n</SubTotDTE>"
        for td, cant in conteo.items()
    )
    cuerpo_dtes = "\n".join(dtes_limpios)

    envio_sin_firma = (
        '<?xml version="1.0" encoding="ISO-8859-1"?>\n'
        '<EnvioBOLETA xmlns="http://www.sii.cl/SiiDte" '
        'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
        'xsi:schemaLocation="http://www.sii.cl/SiiDte EnvioBOLETA_v11.xsd" '
        'version="1.0">\n'
        '<SetDTE ID="SetDoc">\n'
        '<Caratula version="1.0">\n'
        f"<RutEmisor>{rut_emisor}</RutEmisor>\n"
        f"<RutEnvia>{rut_envia}</RutEnvia>\n"
        f"<RutReceptor>{rut_receptor}</RutReceptor>\n"
        f"<FchResol>{fch_resol}</FchResol>\n"
        f"<NroResol>{int(nro_resol)}</NroResol>\n"
        f"<TmstFirmaEnv>{tms_env}</TmstFirmaEnv>\n"
        f"{subtotales}\n"
        "</Caratula>\n"
        f"{cuerpo_dtes}\n"
        "</SetDTE>\n"
        "</EnvioBOLETA>"
    )
    if cert is not None:
        return firmar_envio_boleta_xml(envio_sin_firma, cert)
    return envio_sin_firma

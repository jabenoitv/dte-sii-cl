"""Construcción de XML <DTE> y <EnvioDTE> en ISO-8859-1 y validación estricta contra los esquemas XSD oficiales del SII."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Optional

from lxml import etree

from .caf import CAFInfo
from .firma import CertFirma, firmar_dte_xml, firmar_envio_dte_xml
from .modelos import DocumentoDTE, normalizar_rut
from .ted import construir_ted_xml, escapar_xml_sii

SCHEMAS_DIR = Path(__file__).resolve().parent / "schemas"
_SCHEMAS_CACHE: dict[str, etree.XMLSchema] = {}


class ErrorDTE(RuntimeError):
    pass


def _fmt_dec(valor: float) -> str:
    if float(valor).is_integer():
        return str(int(valor))
    return f"{valor:.6f}".rstrip("0").rstrip(".")


def construir_dte(
    doc: DocumentoDTE,
    caf: CAFInfo,
    cert: Optional[CertFirma] = None,
    timestamp_firma: Optional[str] = None,
    permitir_caf_vencido: bool = False,
    incluir_xmlns_raiz: bool = False,
) -> str:
    """Construye el XML <DTE version="1.0"> completo con <TED> y (si se pasa cert) firma XMLDSig."""
    tms = timestamp_firma or datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
    doc_id = f"F{doc.folio}T{doc.tipo_dte}"
    tot = doc.calcular_totales()

    lineas: list[str] = []
    ns_attr = ' xmlns="http://www.sii.cl/SiiDte"' if incluir_xmlns_raiz else ""
    lineas.append(f'<DTE{ns_attr} version="1.0">')
    lineas.append(f'<Documento ID="{doc_id}">')

    # 1. Encabezado -> IdDoc
    lineas.append("<Encabezado>")
    lineas.append("<IdDoc>")
    lineas.append(f"<TipoDTE>{doc.tipo_dte}</TipoDTE>")
    lineas.append(f"<Folio>{doc.folio}</Folio>")
    lineas.append(f"<FchEmis>{doc.fecha_emision}</FchEmis>")
    if doc.tipo_despacho is not None:
        lineas.append(f"<TipoDespacho>{int(doc.tipo_despacho)}</TipoDespacho>")
    if doc.ind_traslado is not None:
        lineas.append(f"<IndTraslado>{int(doc.ind_traslado)}</IndTraslado>")
    if doc.forma_pago is not None and doc.tipo_dte in (33, 34):
        lineas.append(f"<FmaPago>{int(doc.forma_pago)}</FmaPago>")
    lineas.append("</IdDoc>")

    # 2. Encabezado -> Emisor
    em = doc.emisor
    lineas.append("<Emisor>")
    lineas.append(f"<RUTEmisor>{em.rut}</RUTEmisor>")
    lineas.append(f"<RznSoc>{escapar_xml_sii(em.razon_social, 100)}</RznSoc>")
    lineas.append(f"<GiroEmis>{escapar_xml_sii(em.giro, 80)}</GiroEmis>")
    if em.telefono:
        lineas.append(f"<Telefono>{escapar_xml_sii(em.telefono, 20)}</Telefono>")
    if em.correo:
        lineas.append(f"<CorreoEmisor>{escapar_xml_sii(em.correo, 80)}</CorreoEmisor>")
    for ac in em.actecos[:4]:
        lineas.append(f"<Acteco>{int(ac)}</Acteco>")
    if em.cdg_sii_sucur:
        lineas.append(f"<CdgSIISucur>{int(em.cdg_sii_sucur)}</CdgSIISucur>")
    lineas.append(f"<DirOrigen>{escapar_xml_sii(em.direccion_origen, 70)}</DirOrigen>")
    lineas.append(f"<CmnaOrigen>{escapar_xml_sii(em.comuna_origen, 20)}</CmnaOrigen>")
    lineas.append(f"<CiudadOrigen>{escapar_xml_sii(em.ciudad_origen, 20)}</CiudadOrigen>")
    lineas.append("</Emisor>")

    # 3. Encabezado -> Receptor
    rc = doc.receptor
    lineas.append("<Receptor>")
    lineas.append(f"<RUTRecep>{rc.rut}</RUTRecep>")
    lineas.append(f"<RznSocRecep>{escapar_xml_sii(rc.razon_social, 100)}</RznSocRecep>")
    if rc.giro:
        lineas.append(f"<GiroRecep>{escapar_xml_sii(rc.giro, 40)}</GiroRecep>")
    if rc.contacto:
        lineas.append(f"<Contacto>{escapar_xml_sii(rc.contacto, 80)}</Contacto>")
    if rc.correo:
        lineas.append(f"<CorreoRecep>{escapar_xml_sii(rc.correo, 80)}</CorreoRecep>")
    lineas.append(f"<DirRecep>{escapar_xml_sii(rc.direccion, 70)}</DirRecep>")
    lineas.append(f"<CmnaRecep>{escapar_xml_sii(rc.comuna, 20)}</CmnaRecep>")
    lineas.append(f"<CiudadRecep>{escapar_xml_sii(rc.ciudad, 20)}</CiudadRecep>")
    lineas.append("</Receptor>")

    # 4. Encabezado -> Transporte (Guía 52 / Factura con despacho, incluyendo campos Res. Ex. 144/2026)
    if doc.transporte is not None:
        tr = doc.transporte
        lineas.append("<Transporte>")
        if tr.patente:
            lineas.append(f"<Patente>{escapar_xml_sii(tr.patente, 8)}</Patente>")
        if tr.patente_carro:
            lineas.append(f"<PatenteCarro>{escapar_xml_sii(tr.patente_carro, 8)}</PatenteCarro>")
        if tr.rut_transportista:
            lineas.append(f"<RUTTrans>{tr.rut_transportista}</RUTTrans>")
        if tr.chofer is not None:
            lineas.append("<Chofer>")
            lineas.append(f"<RUTChofer>{tr.chofer.rut_chofer}</RUTChofer>")
            lineas.append(f"<NombreChofer>{escapar_xml_sii(tr.chofer.nombre_chofer, 30)}</NombreChofer>")
            lineas.append("</Chofer>")
        if tr.direccion_destino:
            lineas.append(f"<DirDest>{escapar_xml_sii(tr.direccion_destino, 70)}</DirDest>")
        if tr.comuna_destino:
            lineas.append(f"<CmnaDest>{escapar_xml_sii(tr.comuna_destino, 20)}</CmnaDest>")
        if tr.ciudad_destino:
            lineas.append(f"<CiudadDest>{escapar_xml_sii(tr.ciudad_destino, 20)}</CiudadDest>")
        if tr.fecha_salida:
            lineas.append(f"<FchSalida>{tr.fecha_salida}</FchSalida>")
        if tr.hora_salida:
            lineas.append(f"<HraSalida>{tr.hora_salida}</HraSalida>")
        if tr.fecha_llegada:
            lineas.append(f"<FchLlegada>{tr.fecha_llegada}</FchLlegada>")
        lineas.append("</Transporte>")

    # 5. Encabezado -> Totales
    lineas.append("<Totales>")
    if tot["MntNeto"] > 0:
        lineas.append(f"<MntNeto>{int(tot['MntNeto'])}</MntNeto>")
    if tot["MntExe"] > 0 or doc.tipo_dte == 34:
        lineas.append(f"<MntExe>{int(tot['MntExe'])}</MntExe>")
    if tot["MntNeto"] > 0:
        lineas.append(f"<TasaIVA>{_fmt_dec(doc.tasa_iva)}</TasaIVA>")
        lineas.append(f"<IVA>{int(tot['IVA'])}</IVA>")
    lineas.append(f"<MntTotal>{int(tot['MntTotal'])}</MntTotal>")
    lineas.append("</Totales>")
    lineas.append("</Encabezado>")

    # 6. Detalle (1..60)
    for idx, it in enumerate(doc.items, 1):
        lineas.append("<Detalle>")
        lineas.append(f"<NroLinDet>{idx}</NroLinDet>")
        if it.codigo_tipo and it.codigo_valor:
            lineas.append("<CdgItem>")
            lineas.append(f"<TpoCodigo>{escapar_xml_sii(it.codigo_tipo, 10)}</TpoCodigo>")
            lineas.append(f"<VlrCodigo>{escapar_xml_sii(it.codigo_valor, 35)}</VlrCodigo>")
            lineas.append("</CdgItem>")
        if it.exento:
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

    # 7. DscRcgGlobal (0..20)
    for idx, dr in enumerate(doc.descuentos_recargos, 1):
        lineas.append("<DscRcgGlobal>")
        lineas.append(f"<NroLinDR>{idx}</NroLinDR>")
        lineas.append(f"<TpoMov>{dr.tipo_movimiento}</TpoMov>")
        if dr.glosa:
            lineas.append(f"<GlosaDR>{escapar_xml_sii(dr.glosa, 45)}</GlosaDR>")
        lineas.append(f"<TpoValor>{dr.tipo_valor}</TpoValor>")
        lineas.append(f"<ValorDR>{_fmt_dec(dr.valor)}</ValorDR>")
        if dr.exento:
            lineas.append("<IndExeDR>1</IndExeDR>")
        lineas.append("</DscRcgGlobal>")

    # 8. Referencia (0..40)
    for idx, ref in enumerate(doc.referencias, 1):
        lineas.append("<Referencia>")
        lineas.append(f"<NroLinRef>{idx}</NroLinRef>")
        lineas.append(f"<TpoDocRef>{escapar_xml_sii(ref.tipo_doc_ref, 3)}</TpoDocRef>")
        lineas.append(f"<FolioRef>{escapar_xml_sii(ref.folio_ref, 18)}</FolioRef>")
        lineas.append(f"<FchRef>{ref.fecha_ref}</FchRef>")
        if ref.cod_ref is not None:
            lineas.append(f"<CodRef>{int(ref.cod_ref)}</CodRef>")
        if ref.razon_ref:
            lineas.append(f"<RazonRef>{escapar_xml_sii(ref.razon_ref, 90)}</RazonRef>")
        lineas.append("</Referencia>")

    # 9. TED y TmstFirma
    ted_xml = construir_ted_xml(doc, caf, timestamp_ted=tms, permitir_caf_vencido=permitir_caf_vencido)
    lineas.append(ted_xml)
    lineas.append(f"<TmstFirma>{tms}</TmstFirma>")
    lineas.append("</Documento>")
    lineas.append("</DTE>")

    xml_dte = "\n".join(lineas)
    if cert is not None:
        xml_dte = firmar_dte_xml(xml_dte, cert)
    return xml_dte


def construir_envio_dte(
    dtes_xml: list[str],
    rut_emisor: str,
    rut_envia: str,
    rut_receptor: str = "60803000-K",
    fch_resol: str = "2026-11-18",
    nro_resol: int = 0,
    cert: Optional[CertFirma] = None,
    timestamp_firma_env: Optional[str] = None,
) -> str:
    """Empaqueta 1 o más <DTE> firmados en un sobre <EnvioDTE version="1.0"> firmado y listo para el SII o receptor."""
    if not dtes_xml:
        raise ErrorDTE("construir_envio_dte requiere al menos un DTE")
    # La carátula exige RUT sin puntos (XSD: [0-9]+-([0-9]|K)); el CLI recibe "11.111.111-1" desde --rut-envia.
    rut_emisor, rut_envia, rut_receptor = (normalizar_rut(r) for r in (rut_emisor, rut_envia, rut_receptor))
    tms_env = timestamp_firma_env or datetime.now().strftime("%Y-%m-%dT%H:%M:%S")

    # Contar DTEs por tipo en orden de aparición
    conteo: dict[int, int] = {}
    dtes_limpios: list[str] = []
    parser_iso = etree.XMLParser(encoding="iso-8859-1")
    for raw_dte in dtes_xml:
        s = raw_dte.strip()
        if s.startswith("<?xml"):
            s = s.split("?>", 1)[1].strip()
        # El <DTE> conserva su propio xmlns="http://www.sii.cl/SiiDte": el SII valida la firma de cada DTE
        # extrayéndolo como documento independiente. Quitarle el xmlns (aunque <EnvioDTE> lo declare) deja
        # <Documento> sin namespace al revalidar y produce DTE-3-505 "Firma DTE Incorrecta" en el 100% de los
        # DTE (Maullín, tracks 0264321932, 0264322022 y 0264322068, 23-11-2026). Así lo hace también la
        # librería de referencia facturacion_electronica (envio.py: los DTE se insertan tal cual se firmaron).
        if s.startswith('<DTE version="1.0">'):
            s = s.replace('<DTE version="1.0">', '<DTE xmlns="http://www.sii.cl/SiiDte" version="1.0">', 1)
        el = etree.fromstring(
            s.replace('<DTE version="1.0">', '<DTE xmlns="http://www.sii.cl/SiiDte" version="1.0">', 1).encode("iso-8859-1"),
            parser=parser_iso,
        )
        td = int(el.findtext(".//{http://www.sii.cl/SiiDte}TipoDTE") or 0)
        conteo[td] = conteo.get(td, 0) + 1
        dtes_limpios.append(s)

    subtotales = "\n".join(
        f"<SubTotDTE>\n<TpoDTE>{td}</TpoDTE>\n<NroDTE>{cant}</NroDTE>\n</SubTotDTE>"
        for td, cant in conteo.items()
    )
    cuerpo_dtes = "\n".join(dtes_limpios)

    # Nota: No incluimos xsi:schemaLocation en el nodo raíz antes de firmar porque en lxml C14N hereda el prefijo
    # xmlns:xsi solo si está declarado en EnvioDTE, y al validar contra EnvioDTE_v10.xsd pasa limpio.
    envio_sin_firma = (
        '<?xml version="1.0" encoding="ISO-8859-1"?>\n'
        '<EnvioDTE xmlns="http://www.sii.cl/SiiDte" '
        'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
        'xsi:schemaLocation="http://www.sii.cl/SiiDte EnvioDTE_v10.xsd" '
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
        "</EnvioDTE>"
    )
    if cert is not None:
        return firmar_envio_dte_xml(envio_sin_firma, cert)
    return envio_sin_firma


def _cargar_schema(nombre_xsd: str) -> etree.XMLSchema:
    if nombre_xsd not in _SCHEMAS_CACHE:
        ruta = SCHEMAS_DIR / nombre_xsd
        if not ruta.exists():
            raise ErrorDTE(f"No se encontró el esquema XSD oficial en {ruta}")
        _SCHEMAS_CACHE[nombre_xsd] = etree.XMLSchema(etree.parse(str(ruta)))
    return _SCHEMAS_CACHE[nombre_xsd]


def validar_contra_xsd(xml_bytes_o_str: bytes | str, nombre_xsd: str = "EnvioDTE_v10.xsd") -> tuple[bool, list[str]]:
    """Valida el XML en ISO-8859-1 contra DTE_v10.xsd o EnvioDTE_v10.xsd y devuelve (es_valido, lista_errores)."""
    bruto = xml_bytes_o_str.encode("iso-8859-1") if isinstance(xml_bytes_o_str, str) else xml_bytes_o_str
    doc = etree.fromstring(bruto, parser=etree.XMLParser(encoding="iso-8859-1"))
    schema = _cargar_schema(nombre_xsd)
    ok = schema.validate(doc)
    errores = [f"Línea {e.line}: {e.message}" for e in schema.error_log] if not ok else []
    return ok, errores

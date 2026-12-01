"""Libro de Compras y Ventas electrónico (IEV/IEC, `LibroCV_v10.xsd`) para la certificación SII.

En qué se diferencia de lo que ya estaba: `xml_dte.py` arma DTE y EnvioDTE; nada en el repo armaba el sobre
`<LibroCompraVenta>`. Este módulo lo arma, lo firma sobre `<EnvioLibro ID=...>` reutilizando
`firma._construir_signature_xml` (la misma C14N que el SII ya aceptó en el Set Básico 5199165) y lo valida
contra el XSD oficial antes de subir.

Reglas que vienen de rechazos reales (no inventadas):
- Carátula de certificación: TipoLibro ESPECIAL, TipoEnvio TOTAL, FolioNotificacion 1 (ventas) / 2 (compras)
  (`inst_set_pruebas.pdf` §III-IV del SII). Reusar el folio de notificación de un libro ya cerrado en el mismo
  período da LNC "Libro Cerrado": para re-enviar, usar un folio nuevo.
- Libro de COMPRAS con factura de compra (46) con retención total: `OtrosImp CodImp=15` (NO `IVARetTotal`, que
  es campo de VENTAS) y `MntTotal = Neto`; el resumen suma MntTotal sin restar la retención otra vez
  (si no: LRH "Descuadrado"). Entrega gratuita: `IVANoRec CodIVANoRec=4`, fuera de MntIVA.
  IVA uso común: `IVAUsoComun` en el detalle y `FctProp` + `TotCredIVAUsoComun` en el resumen.
  Fuente: SETMAIL reales del SII documentados por ruraldte-engine (Apache-2.0, `engine/libro-iecv.ts`).
- Todo detalle lleva al menos uno de MntExe/MntNeto/MntIVA; un documento de monto 0 informa `MntExe=0`.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional
import re

from lxml import etree

from .firma import CertFirma, _construir_signature_xml

SII_NS = "http://www.sii.cl/SiiDte"
XSI_NS = "http://www.w3.org/2001/XMLSchema-instance"


@dataclass
class DetalleLibro:
    tipo_doc: int
    folio: int
    fecha: str
    rut: str
    razon_social: str = ""
    tasa_iva: Optional[float] = 19
    monto_exento: int = 0
    monto_neto: int = 0
    monto_iva: int = 0
    iva_uso_comun: int = 0
    iva_no_rec: list[tuple[int, int]] = field(default_factory=list)  # (CodIVANoRec, monto)
    otros_imp: list[tuple[int, float, int]] = field(default_factory=list)  # (CodImp, TasaImp, MntImp)
    factura_compra: bool = False
    monto_total: int = 0


def _el(tag: str, valor) -> str:
    v = valor
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    s = str(v).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return f"<{tag}>{s}</{tag}>"


def _detalle_xml(d: DetalleLibro) -> str:
    p = [_el("TpoDoc", d.tipo_doc)]
    if d.factura_compra:
        p.append(_el("IndFactCompra", 1))
    p.append(_el("NroDoc", d.folio))
    if d.tasa_iva is not None and (d.monto_neto > 0 or d.monto_iva > 0):
        p.append(_el("TasaImp", d.tasa_iva))
    p.append(_el("FchDoc", d.fecha))
    p.append(_el("RUTDoc", d.rut))
    if d.razon_social:
        p.append(_el("RznSoc", d.razon_social[:50]))
    sin_monto = d.monto_exento <= 0 and d.monto_neto <= 0 and d.monto_iva <= 0
    if d.monto_exento > 0 or sin_monto:
        p.append(_el("MntExe", max(d.monto_exento, 0)))
    if d.monto_neto > 0:
        p.append(_el("MntNeto", d.monto_neto))
    if d.monto_iva > 0:
        p.append(_el("MntIVA", d.monto_iva))
    for cod, monto in d.iva_no_rec:
        p.append(f"<IVANoRec>{_el('CodIVANoRec', cod)}{_el('MntIVANoRec', monto)}</IVANoRec>")
    if d.iva_uso_comun > 0:
        p.append(_el("IVAUsoComun", d.iva_uso_comun))
    for cod, tasa, monto in d.otros_imp:
        p.append(f"<OtrosImp>{_el('CodImp', cod)}{_el('TasaImp', tasa)}{_el('MntImp', monto)}</OtrosImp>")
    p.append(_el("MntTotal", d.monto_total))
    return "<Detalle>" + "".join(p) + "</Detalle>"


def _totales_xml(detalles: list[DetalleLibro], fct_prop: Optional[float]) -> str:
    out = []
    for td in sorted({d.tipo_doc for d in detalles}):
        ds = [d for d in detalles if d.tipo_doc == td]
        p = [_el("TpoDoc", td), _el("TotDoc", len(ds)),
             _el("TotMntExe", sum(d.monto_exento for d in ds)),
             _el("TotMntNeto", sum(d.monto_neto for d in ds)),
             _el("TotMntIVA", sum(d.monto_iva for d in ds))]
        no_rec: dict[int, list[int]] = {}
        for d in ds:
            for cod, monto in d.iva_no_rec:
                no_rec.setdefault(cod, []).append(monto)
        for cod in sorted(no_rec):
            p.append(f"<TotIVANoRec>{_el('CodIVANoRec', cod)}{_el('TotOpIVANoRec', len(no_rec[cod]))}"
                     f"{_el('TotMntIVANoRec', sum(no_rec[cod]))}</TotIVANoRec>")
        uso_comun = [d.iva_uso_comun for d in ds if d.iva_uso_comun > 0]
        if uso_comun:
            p.append(_el("TotOpIVAUsoComun", len(uso_comun)))
            p.append(_el("TotIVAUsoComun", sum(uso_comun)))
            if fct_prop is None:
                raise ValueError("Hay IVA de uso común y falta el factor de proporcionalidad (FctProp)")
            p.append(_el("FctProp", fct_prop))
            p.append(_el("TotCredIVAUsoComun", round(sum(uso_comun) * fct_prop)))
        otros: dict[int, int] = {}
        for d in ds:
            for cod, _tasa, monto in d.otros_imp:
                otros[cod] = otros.get(cod, 0) + monto
        for cod in sorted(otros):
            p.append(f"<TotOtrosImp>{_el('CodImp', cod)}{_el('TotMntImp', otros[cod])}</TotOtrosImp>")
        p.append(_el("TotMntTotal", sum(d.monto_total for d in ds)))
        out.append("<TotalesPeriodo>" + "".join(p) + "</TotalesPeriodo>")
    return "<ResumenPeriodo>" + "".join(out) + "</ResumenPeriodo>"


def construir_libro_cv(
    tipo_operacion: str,
    rut_emisor: str,
    rut_envia: str,
    periodo: str,
    fch_resol: str,
    nro_resol: int,
    folio_notificacion: int,
    detalles: list[DetalleLibro],
    tmst_firma: str,
    cert: Optional[CertFirma] = None,
    fct_prop: Optional[float] = None,
    tipo_libro: str = "ESPECIAL",
) -> str:
    """Arma (y firma si se pasa `cert`) un `<LibroCompraVenta>` ESPECIAL/TOTAL. Devuelve el XML ISO-8859-1 como str."""
    # MENSUAL: así arma LibreDTE el Libro de Ventas del set (Certificacion.php::set_pruebas_ventas); con ESPECIAL
    # el SETMAIL salió SRH "El Numero de Lineas de Resumen No Cuadra" aunque el envío fue LOK (23-11-2026).
    if tipo_libro not in ("ESPECIAL", "MENSUAL"):
        raise ValueError("tipo_libro debe ser ESPECIAL o MENSUAL")
    if tipo_operacion not in ("VENTA", "COMPRA"):
        raise ValueError("tipo_operacion debe ser VENTA o COMPRA")
    if not detalles:
        # Un libro vacío no se envía: un dato faltante tiene que verse.
        raise ValueError("Libro sin detalle: no se construye")
    for d in detalles:
        cuadre = d.monto_exento + d.monto_neto + d.monto_iva + sum(m for _, m in d.iva_no_rec) + d.iva_uso_comun
        if not d.otros_imp and cuadre != d.monto_total:
            raise ValueError(f"Detalle {d.tipo_doc}-{d.folio} no cuadra: componentes {cuadre} != MntTotal {d.monto_total}")
    envio_id = f"{'IEV' if tipo_operacion == 'VENTA' else 'IEC'}{periodo.replace('-', '')}F{folio_notificacion}"
    caratula = ("<Caratula>" + _el("RutEmisorLibro", rut_emisor) + _el("RutEnvia", rut_envia)
                + _el("PeriodoTributario", periodo) + _el("FchResol", fch_resol) + _el("NroResol", int(nro_resol))
                + _el("TipoOperacion", tipo_operacion) + _el("TipoLibro", tipo_libro) + _el("TipoEnvio", "TOTAL")
                + (_el("FolioNotificacion", folio_notificacion) if tipo_libro == "ESPECIAL" else "") + "</Caratula>")
    cuerpo = (f'<EnvioLibro ID="{envio_id}">' + caratula + _totales_xml(detalles, fct_prop)
              + "".join(_detalle_xml(d) for d in detalles) + _el("TmstFirma", tmst_firma) + "</EnvioLibro>")
    # Una etiqueta por línea: el gateway DTEUpload del SII es line-based (~4096 caracteres por línea).
    cuerpo = cuerpo.replace("><", ">\n<")
    xml = (
        '<?xml version="1.0" encoding="ISO-8859-1"?>\n'
        f'<LibroCompraVenta xmlns="{SII_NS}" xmlns:xsi="{XSI_NS}" '
        f'xsi:schemaLocation="{SII_NS} LibroCV_v10.xsd" version="1.0">\n'
        f"{cuerpo}\n</LibroCompraVenta>"
    )
    if cert is None:
        return xml
    # Firma sobre <EnvioLibro>, heredando xmlns + xmlns:xsi de <LibroCompraVenta> (igual que SetDTE en EnvioDTE).
    frag = re.search(r"<EnvioLibro\b[^>]*>.*?</EnvioLibro>", xml, flags=re.S).group(0)
    sig = _construir_signature_xml(frag, "EnvioLibro", envio_id, cert, incluir_xmlns_xsi=True)
    i = xml.rfind("</LibroCompraVenta>")
    return xml[:i] + sig + "</LibroCompraVenta>"


def detalles_ventas_desde_envio(envio_xml: bytes | str) -> list[DetalleLibro]:
    """Libro de Ventas del set: un detalle por DTE del EnvioDTE ya aceptado por el SII (mismos montos)."""
    raw = envio_xml.encode("iso-8859-1") if isinstance(envio_xml, str) else envio_xml
    root = etree.fromstring(raw, etree.XMLParser(encoding="iso-8859-1", remove_blank_text=True))
    ns = {"s": SII_NS}
    out = []
    for doc in root.iterfind(".//s:DTE/s:Documento", ns):
        g = lambda path: doc.findtext(path, default="", namespaces=ns)  # noqa: E731
        n = lambda path: int(g(path) or 0)  # noqa: E731
        out.append(DetalleLibro(
            tipo_doc=n("s:Encabezado/s:IdDoc/s:TipoDTE"), folio=n("s:Encabezado/s:IdDoc/s:Folio"),
            fecha=g("s:Encabezado/s:IdDoc/s:FchEmis"),
            rut=g("s:Encabezado/s:Receptor/s:RUTRecep"), razon_social=g("s:Encabezado/s:Receptor/s:RznSocRecep"),
            tasa_iva=float(g("s:Encabezado/s:Totales/s:TasaIVA") or 19),
            monto_exento=n("s:Encabezado/s:Totales/s:MntExe"), monto_neto=n("s:Encabezado/s:Totales/s:MntNeto"),
            monto_iva=n("s:Encabezado/s:Totales/s:IVA"), monto_total=n("s:Encabezado/s:Totales/s:MntTotal"),
        ))
    if not out:
        raise ValueError("El EnvioDTE no trae documentos: no se arma libro de ventas")
    return out


def _parse_bloque_compras(txt: str) -> list[tuple[str, int, int, int, str]]:
    """Lee el bloque 'SET LIBRO DE COMPRAS' del .txt del SII -> [(tipo_texto, folio, exento, afecto, observacion)]."""
    m = re.search(r"SET LIBRO DE COMPRAS.*?={10,}.*?={10,}(.*?)={10,}", txt, flags=re.S)
    if not m:
        raise ValueError("El .txt no trae el bloque SET LIBRO DE COMPRAS")
    lineas = [l.rstrip() for l in m.group(1).splitlines()]
    casos, i = [], 0
    while i < len(lineas):
        cab = re.match(r"^(FACTURA DE COMPRA ELECTRONICA|FACTURA ELECTRONICA|FACTURA|NOTA DE CREDITO|NOTA DE DEBITO)\s+(\d+)\s*$",
                       lineas[i].strip().replace("\t", " "))
        if not cab:
            i += 1
            continue
        obs = lineas[i + 1].strip()
        montos = lineas[i + 2]
        partes = re.split(r"\t+|\s{2,}", montos.strip())
        nums = [int(x) for x in partes if x.strip().isdigit()]
        # Una sola cifra precedida de tabs = columna AFECTO; dos cifras = EXENTO y AFECTO.
        exento, afecto = (nums[0], nums[1]) if len(nums) == 2 else (0, nums[0])
        casos.append((cab.group(1), int(cab.group(2)), exento, afecto, obs))
        i += 3
    return casos


def _dv(rut: int) -> str:
    s, f = 0, 2
    for c in reversed(str(rut)):
        s += int(c) * f
        f = 2 if f == 7 else f + 1
    r = 11 - s % 11
    return {11: "0", 10: "K"}.get(r, str(r))


def detalles_compras_desde_set(txt: str, fecha: str, rut_proveedor: int = 76192083) -> tuple[list[DetalleLibro], float]:
    """Libro de Compras del set: la nómina ficticia del SII. Devuelve (detalles, FctProp)."""
    rut = f"{rut_proveedor}-{_dv(rut_proveedor)}"
    m_fct = re.search(r"PROPORCIONALIDAD\s+DEL IVA ES DE\s+([\d.,]+)", txt.replace("\r", " ").replace("\n", " "))
    fct = float(m_fct.group(1).replace(",", ".")) if m_fct else None
    tipos = {"FACTURA": 30, "FACTURA ELECTRONICA": 33, "NOTA DE CREDITO": 60,
             "NOTA DE DEBITO": 55, "FACTURA DE COMPRA ELECTRONICA": 46}
    out = []
    for tipo_txt, folio, exento, afecto, obs in _parse_bloque_compras(txt):
        iva = round(afecto * 0.19)
        d = DetalleLibro(tipo_doc=tipos[tipo_txt], folio=folio, fecha=fecha, rut=rut,
                         razon_social="PROVEEDOR SET DE PRUEBAS", monto_exento=exento, monto_neto=afecto)
        o = obs.upper()
        if "USO COMUN" in o:
            d.iva_uso_comun = iva
            d.monto_total = afecto + iva
        elif "ENTREGA GRATUITA" in o:
            d.iva_no_rec = [(4, iva)]
            d.monto_total = afecto + iva
        elif "RETENCION TOTAL" in o:
            d.factura_compra = True
            d.monto_iva = iva
            d.otros_imp = [(15, 19, iva)]
            d.monto_total = afecto
        else:
            d.monto_iva = iva
            d.monto_total = exento + afecto + iva
        out.append(d)
    if not out:
        raise ValueError("El set de compras no trae casos")
    return out, fct

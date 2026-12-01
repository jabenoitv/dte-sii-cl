"""Muestras impresas de certificación (etapa DOCUMENTOS IMPRESOS en Maullín), armadas desde el XML YA EMITIDO.

Por qué desde el XML y no reconstruyendo los documentos: el Upload del SII lee el timbre (TED) de cada PDF y lo
compara con el DTE que recibió. Si la muestra se genera de nuevo, el TED cambia (TSTED, folios, receptor) y el SII
responde "Firma TED del timbre no coincide" (le pasó dos veces a ruraldte-engine, ver sus aprendizajes §7). Aquí
cada muestra sale del `<DTE>` exacto que está dentro del EnvioDTE aceptado: el TED se copia tal cual y lo visible
(detalle, totales, referencias) se lee del mismo XML. Además se exige que los totales recalculados cuadren con
`<Totales>` del XML: un PDF cuyo total no coincide con el timbre no se sube.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

from .modelos import (
    DescuentoRecargoGlobal,
    DocumentoDTE,
    EmisorDTE,
    ItemDetalle,
    ReceptorDTE,
    ReferenciaDTE,
)
from .pdf_dte import renderizar_muestra_impresa

NS = "{http://www.sii.cl/SiiDte}"


def _txt(el, tag: str, defecto: str = "") -> str:
    hijo = el.find(NS + tag)
    return (hijo.text or "").strip() if hijo is not None and hijo.text else defecto


def dtes_de_envio(envio_xml: bytes) -> dict[tuple[int, int], str]:
    """{(tipo, folio): '<DTE ...>...</DTE>' original} desde un EnvioDTE, sin re-serializar (el TED queda idéntico)."""
    texto = envio_xml.decode("iso-8859-1")
    out: dict[tuple[int, int], str] = {}
    for m in re.finditer(r"<DTE\b[^>]*>.*?</DTE>", texto, flags=re.S):
        frag = m.group(0)
        td = int(re.search(r"<TipoDTE>(\d+)</TipoDTE>", frag).group(1))
        fo = int(re.search(r"<Folio>(\d+)</Folio>", frag).group(1))
        out[(td, fo)] = frag
    return out


def documento_desde_dte_xml(dte_xml: str) -> DocumentoDTE:
    """Reconstruye el DocumentoDTE visible desde un `<DTE>` y verifica que sus totales cuadren con `<Totales>`."""
    from lxml import etree

    raiz = etree.fromstring(dte_xml.encode("iso-8859-1"), etree.XMLParser(encoding="iso-8859-1"))
    doc_el = raiz.find(NS + "Documento")
    enc = doc_el.find(NS + "Encabezado")
    iddoc, em_el, rc_el, tot_el = (enc.find(NS + t) for t in ("IdDoc", "Emisor", "Receptor", "Totales"))

    emisor = EmisorDTE(
        rut=_txt(em_el, "RUTEmisor"), razon_social=_txt(em_el, "RznSoc"), giro=_txt(em_el, "GiroEmis"),
        actecos=[int(a.text) for a in em_el.findall(NS + "Acteco")],
        direccion_origen=_txt(em_el, "DirOrigen"), comuna_origen=_txt(em_el, "CmnaOrigen"),
        ciudad_origen=_txt(em_el, "CiudadOrigen"),
    )
    receptor = ReceptorDTE(
        rut=_txt(rc_el, "RUTRecep"), razon_social=_txt(rc_el, "RznSocRecep"), giro=_txt(rc_el, "GiroRecep"),
        direccion=_txt(rc_el, "DirRecep"), comuna=_txt(rc_el, "CmnaRecep"), ciudad=_txt(rc_el, "CiudadRecep"),
    )
    items = []
    for d in doc_el.findall(NS + "Detalle"):
        qty = _txt(d, "QtyItem")
        items.append(ItemDetalle(
            nombre=_txt(d, "NmbItem"),
            cantidad=float(qty) if qty else 0.0,
            precio_unitario=float(_txt(d, "PrcItem", "0")),
            monto_item=int(_txt(d, "MontoItem", "0")),
            unidad=_txt(d, "UnmdItem"),
            exento=_txt(d, "IndExe") == "1",
            descuento_monto=int(_txt(d, "DescuentoMonto", "0")),
        ))
    globales = [
        DescuentoRecargoGlobal(
            tipo_movimiento=_txt(g, "TpoMov"), tipo_valor=_txt(g, "TpoValor"), valor=float(_txt(g, "ValorDR")),
            glosa=_txt(g, "GlosaDR"), exento=_txt(g, "IndExeDR") == "1",
        )
        for g in doc_el.findall(NS + "DscRcgGlobal")
    ]
    refs = [
        ReferenciaDTE(
            tipo_doc_ref=_txt(r, "TpoDocRef"), folio_ref=_txt(r, "FolioRef"), fecha_ref=_txt(r, "FchRef"),
            cod_ref=int(_txt(r, "CodRef")) if _txt(r, "CodRef") else None, razon_ref=_txt(r, "RazonRef"),
        )
        for r in doc_el.findall(NS + "Referencia")
    ]
    tasa = _txt(tot_el, "TasaIVA")
    doc = DocumentoDTE(
        tipo_dte=int(_txt(iddoc, "TipoDTE")), folio=int(_txt(iddoc, "Folio")), fecha_emision=_txt(iddoc, "FchEmis"),
        emisor=emisor, receptor=receptor, items=items, descuentos_recargos=globales, referencias=refs,
        **({"tasa_iva": float(tasa)} if tasa else {}),
    )
    calc = doc.calcular_totales()
    for campo in ("MntNeto", "MntExe", "IVA", "MntTotal"):
        en_xml = int(_txt(tot_el, campo, "0"))
        if int(calc[campo]) != en_xml:
            raise ValueError(f"DTE {doc.tipo_dte} folio {doc.folio}: {campo} impreso {calc[campo]} != XML {en_xml}")
    return doc


def generar_muestras(
    envios: list[tuple[Path, Optional[list[tuple[int, int]]]]],
    out_dir: Path,
    nro_resol: int = 0,
    anio_resol: int = 2026,
    oficina_sii: str = "RANCAGUA",
    razon_social_impresa: Optional[str] = None,
) -> list[Path]:
    """Por cada EnvioDTE (y su selección de (tipo, folio); None = todos) genera la copia tributaria y, en 33/34/52,
    la cedible, cada una en su propio PDF de una página. Las NC/ND no llevan cedible ni acuse (Manual 1.4)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    rutas: list[Path] = []
    for envio_path, seleccion in envios:
        dtes = dtes_de_envio(envio_path.read_bytes())
        claves = seleccion or sorted(dtes)
        faltan = [k for k in claves if k not in dtes]
        if faltan:
            raise ValueError(f"{envio_path.name} no contiene los DTE {faltan}")
        for td, fo in claves:
            doc = documento_desde_dte_xml(dtes[(td, fo)])
            for cedible in ((False, True) if td in (33, 34, 52) else (False,)):
                ruta = out_dir / f"DTE_{td}_F{fo}{'_CEDIBLE' if cedible else ''}.pdf"
                renderizar_muestra_impresa(doc, dtes[(td, fo)], ruta, cedible=cedible, nro_resol=nro_resol,
                                           anio_resol=anio_resol, oficina_sii=oficina_sii,
                                           razon_social_impresa=razon_social_impresa)
                rutas.append(ruta)
    return rutas

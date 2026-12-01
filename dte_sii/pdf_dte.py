"""Generación de código de barras bidimensional PDF417 del <TED> e impresión de PDF tributario SII (con copia CEDIBLE)."""
from __future__ import annotations

import io
import re
import textwrap
from pathlib import Path
from typing import Optional

import pdf417gen

from .modelos import TIPOS_DTE_VALIDOS, DocumentoDTE

try:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, letter
    from reportlab.lib.units import cm
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas
    _TIENE_REPORTLAB = True
except ImportError:
    _TIENE_REPORTLAB = False


def _fmt_clp(monto: int | float) -> str:
    return "$" + f"{int(round(monto)):,}".replace(",", ".")


def _fmt_rut(rut: str) -> str:
    """'76111111-6' -> '76.111.111-6' (el Manual de Muestras Impresas exige separador de miles en el recuadro)."""
    cuerpo, _, dv = (rut or "").partition("-")
    return f"{int(cuerpo):,}".replace(",", ".") + "-" + dv if cuerpo.isdigit() else rut


NOMBRES_DOC_REF = {
    "33": "Factura Electrónica", "34": "Factura No Afecta o Exenta Electrónica", "52": "Guía de Despacho Electrónica",
    "56": "Nota de Débito Electrónica", "61": "Nota de Crédito Electrónica", "30": "Factura", "801": "Orden de Compra",
    "802": "Nota de Pedido", "803": "Contrato", "SET": "SET",
}
CODREF = {1: "Anula documento", 2: "Corrige texto", 3: "Corrige montos"}


def extraer_ted_plano_para_pdf417(ted_xml_o_dte: str) -> str:
    """Extrae el bloque <TED version="1.0">...</TED> sin saltos de línea entre tags para el código PDF417."""
    m = re.search(r"(<TED\b[^>]*>.*?</TED>)", ted_xml_o_dte, flags=re.S)
    if not m:
        raise ValueError("No se encontró el bloque <TED> para generar el código PDF417")
    return re.sub(r">\s+<", "><", m.group(1).strip())


def generar_pdf417_png_bytes(ted_xml_o_dte: str, columns: int = 11, security_level: int = 5) -> bytes:
    """Genera la imagen PNG del timbre electrónico PDF417 cumpliendo Anexo 2.5 del SII (ECL=5, Byte Compaction)."""
    ted_plano = extraer_ted_plano_para_pdf417(ted_xml_o_dte)
    # Codificar en ISO-8859-1 según Instructivo SII
    datos_bytes = ted_plano.encode("iso-8859-1", errors="replace")
    codes = pdf417gen.encode(
        datos_bytes,
        columns=columns,
        security_level=security_level,
        encoding="iso-8859-1",
    )
    img = pdf417gen.render_image(codes, scale=2, ratio=3, padding=10)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _dibujar_pagina_dte(
    c: canvas.Canvas,
    doc: DocumentoDTE,
    png_pdf417: bytes,
    nro_resol: int,
    anio_resol: int,
    oficina_sii: str,
    es_cedible: bool,
    razon_social_impresa: Optional[str] = None,
) -> None:
    ancho, alto = c._pagesize
    em = doc.emisor
    rc = doc.receptor
    tot = doc.calcular_totales()
    nombre_tipo = TIPOS_DTE_VALIDOS.get(doc.tipo_dte, f"DOCUMENTO ELECTRÓNICO ({doc.tipo_dte})")

    # 1. Recuadro Rojo SII (arriba a la derecha: mínimo 4 x 5.5 cm, borde rojo)
    box_w = 7.2 * cm
    box_h = 3.2 * cm
    box_x = ancho - box_w - 1.5 * cm
    box_y = alto - box_h - 1.5 * cm
    c.setStrokeColor(colors.HexColor("#CC0000"))
    c.setLineWidth(2)
    c.rect(box_x, box_y, box_w, box_h, stroke=1, fill=0)

    c.setFillColor(colors.HexColor("#CC0000"))
    c.setFont("Helvetica-Bold", 11)
    c.drawCentredString(box_x + box_w / 2, box_y + box_h - 0.75 * cm, f"R.U.T.: {_fmt_rut(em.rut)}")
    c.setFont("Helvetica-Bold", 10)
    c.drawCentredString(box_x + box_w / 2, box_y + box_h - 1.55 * cm, nombre_tipo)
    c.setFont("Helvetica-Bold", 12)
    c.drawCentredString(box_x + box_w / 2, box_y + box_h - 2.4 * cm, f"N° {doc.folio}")
    c.setFont("Helvetica-Bold", 9)
    c.drawCentredString(box_x + box_w / 2, box_y - 0.45 * cm, f"S.I.I. - {oficina_sii.upper()}")

    # 2. Datos del Emisor (arriba a la izquierda)
    c.setFillColor(colors.black)
    c.setFont("Helvetica-Bold", 13)
    c.drawString(1.5 * cm, alto - 2.0 * cm, (razon_social_impresa or em.razon_social)[:55])
    c.setFont("Helvetica", 9)
    c.drawString(1.5 * cm, alto - 2.6 * cm, f"Giro: {em.giro[:75]}")
    c.drawString(1.5 * cm, alto - 3.1 * cm, f"Casa Matriz: {em.direccion_origen}, {em.comuna_origen} - {em.ciudad_origen}")
    if em.telefono or em.correo:
        c.drawString(1.5 * cm, alto - 3.6 * cm, f"Contacto: {em.telefono}  {em.correo}".strip())

    # 3. Cuadro Receptor
    rec_y = alto - 8.0 * cm  # bajo "S.I.I. - <oficina>", que va fuera y debajo del recuadro
    c.setStrokeColor(colors.HexColor("#444444"))
    c.setLineWidth(0.8)
    c.rect(1.5 * cm, rec_y, ancho - 3.0 * cm, 2.6 * cm, stroke=1, fill=0)
    c.setFont("Helvetica-Bold", 8.5)
    c.drawString(1.8 * cm, rec_y + 2.1 * cm, "SEÑOR(ES):")
    c.drawString(1.8 * cm, rec_y + 1.6 * cm, "R.U.T.:")
    c.drawString(1.8 * cm, rec_y + 1.1 * cm, "GIRO:")
    c.drawString(1.8 * cm, rec_y + 0.6 * cm, "DIRECCIÓN:")
    c.drawString(12.0 * cm, rec_y + 2.1 * cm, "FECHA EMISIÓN:")
    c.drawString(12.0 * cm, rec_y + 1.6 * cm, "COMUNA:")
    c.drawString(12.0 * cm, rec_y + 1.1 * cm, "CIUDAD:")

    c.setFont("Helvetica", 8.5)
    c.drawString(4.0 * cm, rec_y + 2.1 * cm, rc.razon_social[:55])
    c.drawString(4.0 * cm, rec_y + 1.6 * cm, _fmt_rut(rc.rut))
    c.drawString(4.0 * cm, rec_y + 1.1 * cm, rc.giro[:50])
    c.drawString(4.0 * cm, rec_y + 0.6 * cm, rc.direccion[:50])
    c.drawString(14.8 * cm, rec_y + 2.1 * cm, doc.fecha_emision)
    c.drawString(14.8 * cm, rec_y + 1.6 * cm, rc.comuna[:25])
    c.drawString(14.8 * cm, rec_y + 1.1 * cm, rc.ciudad[:25])

    cursor_y = rec_y - 0.5 * cm

    # Si hay Transporte (ej. Guía 52)
    if doc.transporte is not None:
        tr = doc.transporte
        c.rect(1.5 * cm, cursor_y - 1.1 * cm, ancho - 3.0 * cm, 1.1 * cm, stroke=1, fill=0)
        c.setFont("Helvetica-Bold", 8)
        chofer_txt = f"{tr.chofer.nombre_chofer} ({tr.chofer.rut_chofer})" if tr.chofer else "-"
        c.drawString(
            1.8 * cm,
            cursor_y - 0.5 * cm,
            f"TRANSPORTE · Patente: {tr.patente or '-'} | Carro: {tr.patente_carro or '-'} | Chofer: {chofer_txt}",
        )
        c.drawString(
            1.8 * cm,
            cursor_y - 0.95 * cm,
            f"Destino: {tr.direccion_destino} ({tr.comuna_destino}) | Salida: {tr.fecha_salida} {tr.hora_salida}",
        )
        cursor_y -= 1.4 * cm

    # Si hay Referencias (ej. OC 801 o NC 61)
    if doc.referencias:
        # Manual de Muestras Impresas 1.1.7: tipo de documento en palabras, folio, fecha y motivo.
        refs = doc.referencias[:3]
        alto_ref = 0.55 * cm + 0.42 * cm * len(refs)
        c.rect(1.5 * cm, cursor_y - alto_ref, ancho - 3.0 * cm, alto_ref, stroke=1, fill=0)
        c.setFont("Helvetica-Bold", 8)
        c.drawString(1.8 * cm, cursor_y - 0.42 * cm, "REFERENCIAS A OTROS DOCUMENTOS")
        c.setFont("Helvetica", 8)
        for k, r in enumerate(refs):
            motivo = (CODREF.get(int(r.cod_ref)) + ": " if r.cod_ref else "") + (r.razon_ref or "")
            linea = (f"{NOMBRES_DOC_REF.get(str(r.tipo_doc_ref), 'Documento ' + str(r.tipo_doc_ref))}  N° {r.folio_ref}"
                     f"  Fecha: {r.fecha_ref}  Motivo: {motivo}")
            c.drawString(1.8 * cm, cursor_y - 0.84 * cm - 0.42 * cm * k, linea[:115])
        cursor_y -= alto_ref + 0.3 * cm

    # 4. Tabla de Detalle
    tabla_top = cursor_y
    c.setFillColor(colors.HexColor("#EEEEEE"))
    c.rect(1.5 * cm, tabla_top - 0.6 * cm, ancho - 3.0 * cm, 0.6 * cm, stroke=1, fill=1)
    c.setFillColor(colors.black)
    c.setFont("Helvetica-Bold", 8)
    c.drawString(1.7 * cm, tabla_top - 0.42 * cm, "CÓDIGO")
    c.drawString(4.0 * cm, tabla_top - 0.42 * cm, "DESCRIPCIÓN")
    c.drawRightString(12.2 * cm, tabla_top - 0.42 * cm, "CANT.")
    c.drawRightString(14.6 * cm, tabla_top - 0.42 * cm, "P. UNITARIO")
    c.drawRightString(16.6 * cm, tabla_top - 0.42 * cm, "DSCTO.")
    c.drawRightString(ancho - 1.7 * cm, tabla_top - 0.42 * cm, "VALOR")

    fila_y = tabla_top - 1.1 * cm
    c.setFont("Helvetica", 8.5)
    for it in doc.items[:22]:
        cod = it.codigo_valor[:12] if it.codigo_valor else "-"
        c.drawString(1.7 * cm, fila_y, cod)
        marca = " (EXENTO)" if it.exento and "EXENTO" not in it.nombre.upper() else ""
        # La descripción completa: el SII revisa que la NC diga "Donde dice... debe decir..." entero (Manual 1.4).
        lineas_desc = textwrap.wrap(it.nombre + marca, 44) or [""]
        for k, linea in enumerate(lineas_desc):
            c.drawString(4.0 * cm, fila_y - 0.38 * cm * k, linea)
        c.drawRightString(12.2 * cm, fila_y, f"{it.cantidad:g} {it.unidad}".strip() if it.cantidad else "")
        c.drawRightString(14.6 * cm, fila_y, _fmt_clp(it.precio_unitario) if it.precio_unitario else "")
        c.drawRightString(16.6 * cm, fila_y, _fmt_clp(it.descuento_monto) if it.descuento_monto else "")
        c.drawRightString(ancho - 1.7 * cm, fila_y, _fmt_clp(it.monto_item or 0))
        fila_y -= 0.5 * cm + 0.38 * cm * (len(lineas_desc) - 1)

    # Descuentos/recargos globales: se muestran sobre los totales para que el neto impreso se pueda reconstruir.
    if doc.descuentos_recargos:
        fila_y -= 0.2 * cm
        c.setFont("Helvetica-Bold", 8)
        for dr in doc.descuentos_recargos:
            tipo = "DESCUENTO" if dr.tipo_movimiento == "D" else "RECARGO"
            valor = f"{dr.valor:g}%" if dr.tipo_valor == "%" else _fmt_clp(dr.valor)
            c.drawString(4.0 * cm, fila_y, f"{tipo} GLOBAL {valor} {dr.glosa}".strip()[:70])
            fila_y -= 0.5 * cm

    # 5. Pie: Timbre PDF417 a la izquierda + Totales a la derecha
    # Manual de Muestras Impresas 1.5: a >= 2 cm del borde izquierdo, entre 2x5 y 4x9 cm, sin deformar
    # (la lectura automática del Upload decodifica la imagen), y bajo él "Timbre Electrónico SII" y la resolución.
    pie_y = 3.2 * cm
    img_reader = ImageReader(io.BytesIO(png_pdf417))
    iw, ih = img_reader.getSize()
    escala = min(8.5 * cm / iw, 3.6 * cm / ih)
    tw, th = iw * escala, ih * escala
    tx = 2.2 * cm
    c.drawImage(img_reader, tx, pie_y + 1.1 * cm, width=tw, height=th)
    c.setFont("Helvetica", 7.5)
    c.drawCentredString(tx + tw / 2, pie_y + 0.7 * cm, "Timbre Electrónico SII")
    c.drawCentredString(tx + tw / 2, pie_y + 0.3 * cm, f"Res. {nro_resol} de {anio_resol} - Verifique documento: www.sii.cl")

    # Cuadro de Totales
    tot_x = 12.5 * cm
    tot_w = ancho - tot_x - 1.5 * cm
    c.rect(tot_x, pie_y + 1.0 * cm, tot_w, 3.0 * cm, stroke=1, fill=0)
    c.setFont("Helvetica-Bold", 9)
    # Manual 1.4: con solo montos exentos no se imprimen Neto ni IVA; el IVA siempre lleva la tasa.
    solo_exento = tot["MntNeto"] == 0 and tot["MntExe"] > 0
    if not solo_exento:
        c.drawString(tot_x + 0.4 * cm, pie_y + 3.4 * cm, "MONTO NETO:")
        c.drawRightString(tot_x + tot_w - 0.4 * cm, pie_y + 3.4 * cm, _fmt_clp(tot["MntNeto"]))
    if tot["MntExe"] > 0:
        c.drawString(tot_x + 0.4 * cm, pie_y + 2.8 * cm, "MONTO EXENTO:")
        c.drawRightString(tot_x + tot_w - 0.4 * cm, pie_y + 2.8 * cm, _fmt_clp(tot["MntExe"]))
    if not solo_exento:
        c.drawString(tot_x + 0.4 * cm, pie_y + 2.2 * cm, f"I.V.A. ({doc.tasa_iva:g}%):")
        c.drawRightString(tot_x + tot_w - 0.4 * cm, pie_y + 2.2 * cm, _fmt_clp(tot["IVA"]))
    c.setFont("Helvetica-Bold", 10.5)
    c.drawString(tot_x + 0.4 * cm, pie_y + 1.4 * cm, "TOTAL:")
    c.drawRightString(tot_x + tot_w - 0.4 * cm, pie_y + 1.4 * cm, _fmt_clp(tot["MntTotal"]))

    # 6. Cuadro acuse de recibo Ley 19.983 si es copia CEDIBLE
    if es_cedible:
        c.rect(1.5 * cm, 1.0 * cm, ancho - 3.0 * cm, 1.8 * cm, stroke=1, fill=0)
        c.setFont("Helvetica", 7.5)
        c.drawString(1.8 * cm, 2.35 * cm, "Nombre: _________________________________  R.U.T.: ____________________  Firma: ____________________")
        c.drawString(1.8 * cm, 1.85 * cm, "Fecha: _______________  Recinto: _____________________________________")
        c.setFont("Helvetica-Oblique", 6.8)
        c.drawString(1.8 * cm, 1.45 * cm, "El acuse de recibo que se declara en este acto, de acuerdo a lo dispuesto en la letra b) "
                     "del Art. 4°, y la letra c) del Art. 5° de la Ley 19.983,")
        c.drawString(1.8 * cm, 1.15 * cm, "acredita que la entrega de mercaderías o servicio(s) prestado(s) ha(n) sido recibido(s).")
        leyenda = "CEDIBLE CON SU FACTURA" if doc.tipo_dte == 52 else "CEDIBLE"
        c.setFillColor(colors.HexColor("#CC0000"))
        c.setFont("Helvetica-Bold", 10)
        c.drawRightString(ancho - 1.5 * cm, 0.55 * cm, leyenda)

    c.showPage()


def _dibujar_pagina_dte_pillow(
    doc: DocumentoDTE,
    png_pdf417: bytes,
    nro_resol: int,
    anio_resol: int,
    oficina_sii: str,
    es_cedible: bool,
):
    from PIL import Image, ImageDraw
    im = Image.new("RGB", (1275, 1650), "white")
    dr = ImageDraw.Draw(im)
    em = doc.emisor
    rc = doc.receptor
    tot = doc.calcular_totales()
    nombre_tipo = TIPOS_DTE_VALIDOS.get(doc.tipo_dte, f"DOCUMENTO ELECTRONICO ({doc.tipo_dte})")

    dr.rectangle([780, 60, 1200, 250], outline="#CC0000", width=4)
    dr.text((830, 85), f"R.U.T.: {em.rut}", fill="#CC0000")
    dr.text((810, 130), nombre_tipo[:32], fill="#CC0000")
    dr.text((860, 175), f"N° {doc.folio}", fill="#CC0000")
    dr.text((840, 260), f"S.I.I. - {oficina_sii.upper()}", fill="#CC0000")

    dr.text((75, 80), em.razon_social[:55], fill="black")
    dr.text((75, 115), f"Giro: {em.giro[:75]}", fill="black")
    dr.text((75, 145), f"Casa Matriz: {em.direccion_origen}, {em.comuna_origen} - {em.ciudad_origen}", fill="black")

    dr.rectangle([75, 310, 1200, 470], outline="#444444", width=2)
    dr.text((95, 325), f"SENOR(ES): {rc.razon_social[:55]}", fill="black")
    dr.text((95, 355), f"R.U.T.: {rc.rut}", fill="black")
    dr.text((95, 385), f"GIRO: {rc.giro[:50]}", fill="black")
    dr.text((95, 415), f"DIRECCION: {rc.direccion[:50]} ({rc.comuna})", fill="black")
    dr.text((800, 325), f"FECHA EMISION: {doc.fecha_emision}", fill="black")

    y = 510
    dr.rectangle([75, y, 1200, y + 36], fill="#EEEEEE", outline="#444444")
    dr.text((90, y + 10), "DESCRIPCION", fill="black")
    dr.text((780, y + 10), "CANT.", fill="black")
    dr.text((920, y + 10), "P. UNITARIO", fill="black")
    dr.text((1080, y + 10), "VALOR", fill="black")
    y += 50
    for it in doc.items[:20]:
        dr.text((90, y), it.nombre[:55], fill="black")
        dr.text((780, y), f"{it.cantidad:g} {it.unidad}".strip(), fill="black")
        dr.text((920, y), _fmt_clp(it.precio_unitario), fill="black")
        dr.text((1080, y), _fmt_clp(it.monto_item or 0), fill="black")
        y += 30

    img_417 = Image.open(io.BytesIO(png_pdf417)).convert("RGB").resize((520, 175))
    im.paste(img_417, (75, 1220))
    dr.text((220, 1405), "Timbre Electronico SII", fill="black")
    dr.text((150, 1425), f"Res. {nro_resol} de {anio_resol} - Verifique documento: www.sii.cl", fill="black")

    dr.rectangle([750, 1220, 1200, 1410], outline="#444444", width=2)
    dr.text((775, 1245), f"MONTO NETO:   {_fmt_clp(tot['MntNeto'])}", fill="black")
    dr.text((775, 1285), f"MONTO EXENTO: {_fmt_clp(tot['MntExe'])}", fill="black")
    dr.text((775, 1325), f"I.V.A. ({doc.tasa_iva:g}%):  {_fmt_clp(tot['IVA'])}", fill="black")
    dr.text((775, 1370), f"TOTAL:        {_fmt_clp(tot['MntTotal'])}", fill="black")

    if es_cedible:
        dr.rectangle([75, 1470, 1200, 1580], outline="#444444", width=2)
        dr.text((95, 1485), "Nombre: _______________________ R.U.T.: _______________ Firma: _______________", fill="black")
        dr.text((95, 1515), "Fecha: ____________ Recinto: ___________________________", fill="black")
        dr.text((95, 1545), "Acuse de recibo Ley 19.983: acredita entrega de mercaderias o servicios.", fill="black")
        leyenda = "CEDIBLE CON SU FACTURA" if doc.tipo_dte == 52 else "CEDIBLE"
        dr.text((980, 1590), leyenda, fill="#CC0000")

    return im


def renderizar_pdf_dte(
    doc: DocumentoDTE,
    dte_xml: str,
    ruta_salida: Optional[str | Path] = None,
    incluir_cedible: bool = True,
    nro_resol: int = 0,
    anio_resol: int = 2026,
    oficina_sii: str = "RANCAGUA",
) -> bytes:
    """Genera el PDF tributario (página original + página CEDIBLE cuando corresponde) con código PDF417 real."""
    png_pdf417 = generar_pdf417_png_bytes(dte_xml)
    if _TIENE_REPORTLAB:
        buf = io.BytesIO()
        c = canvas.Canvas(buf, pagesize=letter)
        c.setTitle(f"DTE_{doc.tipo_dte}_Folio_{doc.folio}")
        _dibujar_pagina_dte(c, doc, png_pdf417, nro_resol, anio_resol, oficina_sii, es_cedible=False)
        if incluir_cedible and doc.tipo_dte in (33, 34, 52):
            _dibujar_pagina_dte(c, doc, png_pdf417, nro_resol, anio_resol, oficina_sii, es_cedible=True)
        c.save()
        pdf_bytes = buf.getvalue()
    else:
        paginas = [_dibujar_pagina_dte_pillow(doc, png_pdf417, nro_resol, anio_resol, oficina_sii, es_cedible=False)]
        if incluir_cedible and doc.tipo_dte in (33, 34, 52):
            paginas.append(_dibujar_pagina_dte_pillow(doc, png_pdf417, nro_resol, anio_resol, oficina_sii, es_cedible=True))
        buf = io.BytesIO()
        paginas[0].save(buf, format="PDF", resolution=150.0, save_all=True, append_images=paginas[1:])
        pdf_bytes = buf.getvalue()
    if ruta_salida is not None:
        Path(ruta_salida).write_bytes(pdf_bytes)
    return pdf_bytes


def renderizar_muestra_impresa(
    doc: DocumentoDTE,
    dte_xml: str,
    ruta_salida: str | Path,
    cedible: bool = False,
    nro_resol: int = 0,
    anio_resol: int = 2026,
    oficina_sii: str = "RANCAGUA",
    razon_social_impresa: Optional[str] = None,
) -> bytes:
    """Muestra impresa para el Upload del SII: UNA página por archivo (tributaria o cedible), hoja A4.

    El "Upload de Muestras Impresas" rechaza archivos con más de una página (Manual de Muestras Impresas 1.5),
    así que la copia cedible va en su propio PDF. A4 porque carta (21,59 cm) excede el ancho máximo de 21,5 cm.
    """
    if not _TIENE_REPORTLAB:
        raise RuntimeError("Las muestras impresas requieren reportlab")
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.setTitle(f"DTE_{doc.tipo_dte}_Folio_{doc.folio}" + ("_CEDIBLE" if cedible else ""))
    _dibujar_pagina_dte(c, doc, generar_pdf417_png_bytes(dte_xml), nro_resol, anio_resol, oficina_sii,
                        es_cedible=cedible, razon_social_impresa=razon_social_impresa)
    c.save()
    pdf = buf.getvalue()
    if len(pdf) > 500 * 1024:
        raise RuntimeError(f"Muestra {doc.tipo_dte}/{doc.folio} pesa {len(pdf)} bytes (máximo SII 500 KB)")
    Path(ruta_salida).write_bytes(pdf)
    return pdf

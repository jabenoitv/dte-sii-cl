"""Generación y verificación del Timbre Electrónico DTE (<TED version="1.0">) según Anexo 2 del Instructivo SII."""
from __future__ import annotations

import base64
import re
from datetime import datetime
from typing import Optional
from xml.sax.saxutils import escape as xml_escape

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from lxml import etree

from .caf import CAFInfo, cargar_llave_privada_caf
from .modelos import DocumentoDTE, limpiar_iso8859_1


def escapar_xml_sii(texto: str, max_len: Optional[int] = None) -> str:
    """Recorta primero a max_len caracteres y luego aplica entidades XML (&amp;, &lt;, &gt;, &quot;, &apos;)."""
    limpio = limpiar_iso8859_1(texto, max_len)
    return xml_escape(limpio, {'"': "&quot;", "'": "&apos;"})


def aplanar_dd_bytes(dd_xml: str | bytes) -> bytes:
    """Elimina saltos de línea y espacios entre tags (>\\s+<) conservando intacto el contenido de elementos terminales."""
    if isinstance(dd_xml, str):
        bruto = dd_xml.encode("iso-8859-1")
    else:
        bruto = dd_xml
    return re.sub(rb">\s+<", b"><", bruto.strip())


def construir_ted_xml(
    doc: DocumentoDTE,
    caf: CAFInfo,
    timestamp_ted: Optional[str] = None,
    permitir_caf_vencido: bool = False,
) -> str:
    """Construye el bloque <TED version="1.0"> firmado con la llave privada <RSASK> del CAF."""
    caf.validar_folio(
        doc.folio,
        tipo_dte=doc.tipo_dte,
        rut_emisor=doc.emisor.rut,
        permitir_vencido=permitir_caf_vencido,
    )
    totales = doc.calcular_totales()
    tsted = timestamp_ted or datetime.now().strftime("%Y-%m-%dT%H:%M:%S")

    rsr = escapar_xml_sii(doc.receptor.razon_social, 40)
    it1 = escapar_xml_sii(doc.items[0].nombre, 40)
    caf_sin_indent = re.sub(r">\s+<", "><", caf.caf_xml_original.strip())

    dd_plano = (
        "<DD>"
        f"<RE>{doc.emisor.rut}</RE>"
        f"<TD>{doc.tipo_dte}</TD>"
        f"<F>{doc.folio}</F>"
        f"<FE>{doc.fecha_emision}</FE>"
        f"<RR>{doc.receptor.rut}</RR>"
        f"<RSR>{rsr}</RSR>"
        f"<MNT>{int(totales['MntTotal'])}</MNT>"
        f"<IT1>{it1}</IT1>"
        f"{caf_sin_indent}"
        f"<TSTED>{tsted}</TSTED>"
        "</DD>"
    )
    dd_bytes = aplanar_dd_bytes(dd_plano)
    llave_priv = cargar_llave_privada_caf(caf.rsask_pem)
    firma_bytes = llave_priv.sign(dd_bytes, padding.PKCS1v15(), hashes.SHA1())
    frmt_b64 = base64.b64encode(firma_bytes).decode("ascii")

    return (
        '<TED version="1.0">\n'
        f"{dd_plano}\n"
        f'<FRMT algoritmo="SHA1withRSA">{frmt_b64}</FRMT>\n'
        "</TED>"
    )


def verificar_ted_xml(ted_xml_o_dte: bytes | str) -> bool:
    """Verifica criptográficamente el <FRMT> de un <TED> contra la llave pública <RSAPK> (<M>, <E>) del <CAF> interno."""
    if isinstance(ted_xml_o_dte, str):
        bruto = ted_xml_o_dte.encode("iso-8859-1")
    else:
        bruto = ted_xml_o_dte

    m_dd = re.search(rb"(<DD>.*?</DD>)", bruto, flags=re.S)
    if not m_dd:
        return False
    dd_flat = aplanar_dd_bytes(m_dd.group(1))

    parser = etree.XMLParser(encoding="iso-8859-1")
    raiz = etree.fromstring(bruto, parser=parser)
    m_b64 = (raiz.findtext(".//{*}RSAPK/{*}M") or raiz.findtext(".//RSAPK/M") or "").strip()
    e_b64 = (raiz.findtext(".//{*}RSAPK/{*}E") or raiz.findtext(".//RSAPK/E") or "").strip()
    frmt_b64 = (raiz.findtext(".//{*}FRMT") or raiz.findtext(".//FRMT") or "").strip()
    if not (m_b64 and e_b64 and frmt_b64):
        return False

    m_int = int.from_bytes(base64.b64decode(m_b64), "big")
    e_int = int.from_bytes(base64.b64decode(e_b64), "big")
    pub = rsa.RSAPublicNumbers(e_int, m_int).public_key()
    try:
        pub.verify(base64.b64decode(frmt_b64), dd_flat, padding.PKCS1v15(), hashes.SHA1())
        return True
    except Exception:  # noqa: BLE001
        return False

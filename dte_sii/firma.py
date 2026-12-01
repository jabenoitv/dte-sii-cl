"""Firma electrónica XMLDSig (C14N http://www.w3.org/TR/2001/REC-xml-c14n-20010315 + rsa-sha1) para <DTE> y <EnvioDTE>."""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import re
import textwrap
from dataclasses import dataclass
from typing import Optional

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import NameOID
from lxml import etree


def _wrap64(texto_b64: str, ancho: int = 64) -> str:
    limpio = re.sub(r"\s+", "", texto_b64)
    return "\n".join(textwrap.wrap(limpio, ancho))


@dataclass
class CertFirma:
    llave_privada: rsa.RSAPrivateKey
    certificado: x509.Certificate
    rut_firmante: str = ""

    @classmethod
    def desde_pfx(cls, pfx_bytes: bytes, password: Optional[str] = None, rut_firmante: str = "") -> "CertFirma":
        pwd = password.encode("utf-8") if password is not None else None
        key, cert, _ = pkcs12.load_key_and_certificates(pfx_bytes, pwd)
        if not isinstance(key, rsa.RSAPrivateKey) or cert is None:
            raise ValueError("El archivo PKCS#12 (.pfx/.p12) no contiene una llave privada RSA y certificado X.509")
        return cls(llave_privada=key, certificado=cert, rut_firmante=rut_firmante)

    @classmethod
    def generar_autofirmado_prueba(
        cls,
        rut_firmante: str = "11111111-1",
        nombre_comun: str = "USUARIO PRUEBA DTE",
    ) -> "CertFirma":
        """Genera un certificado X.509 RSA-2048 autofirmado en memoria para pruebas offline del motor F1."""
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        subject = issuer = x509.Name(
            [
                x509.NameAttribute(NameOID.COUNTRY_NAME, "CL"),
                x509.NameAttribute(NameOID.ORGANIZATION_NAME, "EMPRESA DEMO SPA"),
                x509.NameAttribute(NameOID.COMMON_NAME, nombre_comun),
                x509.NameAttribute(NameOID.SERIAL_NUMBER, rut_firmante),
            ]
        )
        ahora = dt.datetime.now(dt.timezone.utc)
        cert = (
            x509.CertificateBuilder()
            .subject_name(subject)
            .issuer_name(issuer)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(ahora - dt.timedelta(days=1))
            .not_valid_after(ahora + dt.timedelta(days=365))
            .sign(key, hashes.SHA256())
        )
        return cls(llave_privada=key, certificado=cert, rut_firmante=rut_firmante)

    def modulus_b64(self) -> str:
        n = self.llave_privada.public_key().public_numbers().n
        raw = n.to_bytes((n.bit_length() + 7) // 8, "big")
        return _wrap64(base64.b64encode(raw).decode("ascii"))

    def exponent_b64(self) -> str:
        e = self.llave_privada.public_key().public_numbers().e
        raw = e.to_bytes((e.bit_length() + 7) // 8, "big")
        return base64.b64encode(raw).decode("ascii")

    def x509_der_b64(self) -> str:
        der = self.certificado.public_bytes(serialization.Encoding.DER)
        return _wrap64(base64.b64encode(der).decode("ascii"))


def _parse_iso(bruto: bytes) -> etree._Element:
    return etree.fromstring(bruto, parser=etree.XMLParser(encoding="iso-8859-1"))


def _c14n_subarbol_sii(xml_fragmento: str, tag_raiz: str, incluir_xsi: bool = False) -> bytes:
    """Canonicaliza un nodo hijo (<Documento>, <SetDTE>, <SignedInfo>) como raíz de su propio árbol XML.

    Importante: en lxml >= 5, llamar `etree.tostring(hijo, method="c14n")` sobre un nodo que no es raíz
    inyecta `xmlns=""` espurios en los nietos (bug de libxml2 al serializar subárboles con default namespace).
    En cambio, promover el fragmento a raíz con sus namespaces heredados (`xmlns` y opcionalmente `xmlns:xsi`)
    produce exactamente el C14N 1.0 oficial que exige el SII (idéntico al ejemplo `F60T33-ejemplo.xml`).
    """
    s = xml_fragmento.strip()
    if tag_raiz == "SignedInfo":
        ns_decl = 'xmlns="http://www.w3.org/2000/09/xmldsig#"'
    else:
        ns_decl = 'xmlns="http://www.sii.cl/SiiDte"'
    if incluir_xsi and 'xmlns:xsi=' not in s[:200]:
        ns_decl += ' xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"'
    if 'xmlns=' not in s[:160]:
        s = re.sub(rf"^<{tag_raiz}\b", f"<{tag_raiz} {ns_decl}", s, count=1)
    elif incluir_xsi and 'xmlns:xsi=' not in s[:200]:
        s = re.sub(rf"^<{tag_raiz}\b", f'<{tag_raiz} xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"', s, count=1)
    raiz = _parse_iso(s.encode("iso-8859-1"))
    return etree.tostring(raiz, method="c14n")


def _construir_signature_xml(
    xml_fragmento_objetivo: str,
    tag_objetivo: str,
    uri_referencia: str,
    cert: CertFirma,
    incluir_xmlns_xsi: bool = False,
) -> str:
    """Calcula DigestValue (SHA1 sobre C14N del objetivo) y SignatureValue (RSA-SHA1 sobre C14N de SignedInfo)."""
    c14n_target = _c14n_subarbol_sii(xml_fragmento_objetivo, tag_objetivo, incluir_xsi=incluir_xmlns_xsi)
    digest_b64 = base64.b64encode(hashlib.sha1(c14n_target).digest()).decode("ascii")

    signed_info_limpio = (
        "<SignedInfo>\n"
        '<CanonicalizationMethod Algorithm="http://www.w3.org/TR/2001/REC-xml-c14n-20010315"/>\n'
        '<SignatureMethod Algorithm="http://www.w3.org/2000/09/xmldsig#rsa-sha1"/>\n'
        f'<Reference URI="#{uri_referencia}">\n'
        "<Transforms>\n"
        '<Transform Algorithm="http://www.w3.org/TR/2001/REC-xml-c14n-20010315"/>\n'
        "</Transforms>\n"
        '<DigestMethod Algorithm="http://www.w3.org/2000/09/xmldsig#sha1"/>\n'
        f"<DigestValue>{digest_b64}</DigestValue>\n"
        "</Reference>\n"
        "</SignedInfo>"
    )
    c14n_si = _c14n_subarbol_sii(signed_info_limpio, "SignedInfo", incluir_xsi=incluir_xmlns_xsi)
    firma_bytes = cert.llave_privada.sign(c14n_si, padding.PKCS1v15(), hashes.SHA1())
    sig_val_b64 = _wrap64(base64.b64encode(firma_bytes).decode("ascii"))

    return (
        '<Signature xmlns="http://www.w3.org/2000/09/xmldsig#">\n'
        f"{signed_info_limpio}\n"
        f"<SignatureValue>{sig_val_b64}</SignatureValue>\n"
        "<KeyInfo>\n"
        "<KeyValue>\n"
        "<RSAKeyValue>\n"
        f"<Modulus>\n{cert.modulus_b64()}\n</Modulus>\n"
        f"<Exponent>\n{cert.exponent_b64()}\n</Exponent>\n"
        "</RSAKeyValue>\n"
        "</KeyValue>\n"
        "<X509Data>\n"
        f"<X509Certificate>{cert.x509_der_b64()}</X509Certificate>\n"
        "</X509Data>\n"
        "</KeyInfo>\n"
        "</Signature>"
    )


def firmar_dte_xml(dte_xml_sin_firma: str, cert: CertFirma) -> str:
    """Firma un <DTE version="1.0"> sobre su hijo <Documento ID="..."> con xmlns="http://www.sii.cl/SiiDte"."""
    dte_str = dte_xml_sin_firma.strip()
    m_doc = re.search(r"(<Documento\b[^>]*>.*?</Documento>)", dte_str, flags=re.S)
    if not m_doc:
        raise ValueError("El XML <DTE> no contiene un bloque <Documento>...</Documento>")
    doc_frag = m_doc.group(1)
    m_id = re.search(r'\bID="([^"]+)"', doc_frag[:120])
    if not m_id:
        raise ValueError("El nodo <Documento> debe tener atributo ID")

    sig_xml = _construir_signature_xml(doc_frag, "Documento", m_id.group(1), cert, incluir_xmlns_xsi=False)
    idx_cierre = dte_str.rfind("</DTE>")
    if idx_cierre < 0:
        raise ValueError("El XML no cierra con </DTE>")
    return dte_str[:idx_cierre] + sig_xml + "</DTE>"


def firmar_envio_dte_xml(envio_xml_sin_firma: str, cert: CertFirma) -> str:
    """Firma un <EnvioDTE version="1.0"> sobre su hijo <SetDTE ID="SetDoc">."""
    envio_str = envio_xml_sin_firma.strip()
    m_set = re.search(r"(<SetDTE\b[^>]*>.*?</SetDTE>)", envio_str, flags=re.S)
    if not m_set:
        raise ValueError("El XML <EnvioDTE> no contiene un bloque <SetDTE>...</SetDTE>")
    set_frag = m_set.group(1)
    m_id = re.search(r'\bID="([^"]+)"', set_frag[:120])
    set_id = m_id.group(1) if m_id else "SetDoc"

    tiene_xsi = "http://www.w3.org/2001/XMLSchema-instance" in envio_str[:300]
    sig_xml = _construir_signature_xml(set_frag, "SetDTE", set_id, cert, incluir_xmlns_xsi=tiene_xsi)
    idx_cierre = envio_str.rfind("</EnvioDTE>")
    if idx_cierre < 0:
        raise ValueError("El XML no cierra con </EnvioDTE>")
    return envio_str[:idx_cierre] + sig_xml + "</EnvioDTE>"


def verificar_firma_xmldsig(xml_bytes_o_str: bytes | str, tag_objetivo: str = "Documento") -> bool:
    """Verifica tanto el DigestValue (SHA-1 C14N del nodo objetivo) como el SignatureValue RSA-SHA1 con el X509Certificate."""
    texto = xml_bytes_o_str.decode("iso-8859-1") if isinstance(xml_bytes_o_str, bytes) else xml_bytes_o_str
    bruto = texto.encode("iso-8859-1")
    raiz = _parse_iso(bruto)
    ns = {"sii": "http://www.sii.cl/SiiDte", "ds": "http://www.w3.org/2000/09/xmldsig#"}

    m_frag = re.search(rf"(<{tag_objetivo}\b[^>]*>.*?</{tag_objetivo}>)", texto, flags=re.S)
    if not m_frag:
        return False
    frag_objetivo = m_frag.group(1)

    if tag_objetivo == "Documento":
        dte_padre = raiz.find(".//sii:DTE", ns)
        if dte_padre is None:
            dte_padre = raiz if raiz.tag.endswith("DTE") else None
        sig_el = dte_padre.find("ds:Signature", ns) if dte_padre is not None else raiz.find(".//ds:Signature", ns)
        incluir_xsi = False
    else:
        sig_el = raiz.find("ds:Signature", ns)
        incluir_xsi = "http://www.w3.org/2001/XMLSchema-instance" in texto[:300]

    if sig_el is None:
        return False

    # 1. Verificar DigestValue
    c14n_target = _c14n_subarbol_sii(frag_objetivo, tag_objetivo, incluir_xsi=incluir_xsi)
    digest_calc = base64.b64encode(hashlib.sha1(c14n_target).digest()).decode("ascii")
    digest_xml = (sig_el.findtext(".//ds:DigestValue", namespaces=ns) or "").strip()
    if digest_calc != digest_xml:
        return False

    # 2. Verificar SignatureValue contra X509Certificate
    sv_b64 = (sig_el.findtext("ds:SignatureValue", namespaces=ns) or "").strip()
    cert_b64 = (sig_el.findtext(".//ds:X509Certificate", namespaces=ns) or "").strip()
    if not sv_b64 or not cert_b64:
        return False

    # Extraer el bloque <SignedInfo> correspondiente a esta firma
    sigs_raw = re.findall(r"<Signature\b[^>]*>.*?</Signature>", texto, flags=re.S)
    sig_raw = sigs_raw[0] if tag_objetivo == "Documento" else sigs_raw[-1]
    m_si = re.search(r"(<SignedInfo\b[^>]*>.*?</SignedInfo>)", sig_raw, flags=re.S)
    if not m_si:
        return False
    si_frag = m_si.group(1)

    cert = x509.load_der_x509_certificate(base64.b64decode(cert_b64))
    pub = cert.public_key()
    sv_bytes = base64.b64decode(sv_b64)

    for xsi_flag in (incluir_xsi, not incluir_xsi):
        try:
            c14n_bytes = _c14n_subarbol_sii(si_frag, "SignedInfo", incluir_xsi=xsi_flag)
            pub.verify(sv_bytes, c14n_bytes, padding.PKCS1v15(), hashes.SHA1())
            return True
        except Exception:  # noqa: BLE001
            continue
    return False

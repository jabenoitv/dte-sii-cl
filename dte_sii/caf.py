"""Administración de CAF (Código de Autorización de Folios) SII con SQLite transaccional y generador de CAF de prueba."""
from __future__ import annotations

import base64
import re
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Optional

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from lxml import etree

from .modelos import limpiar_iso8859_1, normalizar_rut

VIGENCIA_CAF_DIAS = 183  # ~6 meses según Res. Ex. SII N° 58/2017


class ErrorCAF(RuntimeError):
    pass


@dataclass
class CAFInfo:
    rut_emisor: str
    razon_social: str
    tipo_dte: int
    folio_desde: int
    folio_hasta: int
    fecha_autorizacion: str  # YYYY-MM-DD
    caf_xml_original: str    # El bloque <CAF version="1.0">...</CAF> exacto entregado por el SII
    rsask_pem: str           # Llave privada PEM (<RSASK>) para timbrar <TED>
    rsapubk_pem: str = ""
    idk: int = 100           # <DA><IDK>: 100 = certificación (Maullín), 300 (o !=100) = producción (Palena)

    @property
    def es_produccion(self) -> bool:
        return int(self.idk) != 100

    @property
    def ambiente(self) -> str:
        return "produccion" if self.es_produccion else "certificacion"

    def validar_ambiente(self, ambiente_esperado: str) -> None:
        amb = (ambiente_esperado or "").strip().lower()
        if amb not in ("certificacion", "produccion"):
            raise ErrorCAF(f"Ambiente esperado inválido '{ambiente_esperado}' (use 'certificacion' o 'produccion')")
        if amb == "produccion" and not self.es_produccion:
            raise ErrorCAF(
                f"Bloqueo CAF vs Ambiente: el CAF TipoDTE {self.tipo_dte} [{self.folio_desde}..{self.folio_hasta}] "
                f"tiene <IDK>{self.idk}</IDK> (certificación Maullín) y NO puede usarse en producción (Palena/Rahue)."
            )
        if amb == "certificacion" and self.es_produccion:
            raise ErrorCAF(
                f"Bloqueo CAF vs Ambiente: el CAF TipoDTE {self.tipo_dte} [{self.folio_desde}..{self.folio_hasta}] "
                f"tiene <IDK>{self.idk}</IDK> (PRODUCCIÓN Palena) y NO debe gastarse en certificación (Maullín)."
            )

    @property
    def fecha_vencimiento(self) -> date:
        return date.fromisoformat(self.fecha_autorizacion) + timedelta(days=VIGENCIA_CAF_DIAS)

    def esta_vencido(self, fecha_ref: Optional[date] = None) -> bool:
        hoy = fecha_ref or date.today()
        return hoy > self.fecha_vencimiento

    def validar_folio(self, folio: int, tipo_dte: Optional[int] = None, rut_emisor: Optional[str] = None,
                      permitir_vencido: bool = False, fecha_ref: Optional[date] = None) -> None:
        if tipo_dte is not None and int(tipo_dte) != self.tipo_dte:
            raise ErrorCAF(f"El CAF es para TipoDTE {self.tipo_dte}, pero se intentó timbrar TipoDTE {tipo_dte}")
        if rut_emisor is not None and normalizar_rut(rut_emisor) != self.rut_emisor:
            raise ErrorCAF(f"El CAF pertenece al RUT {self.rut_emisor}, no a {rut_emisor}")
        if not (self.folio_desde <= int(folio) <= self.folio_hasta):
            raise ErrorCAF(f"El folio {folio} está fuera del rango autorizado [{self.folio_desde}, {self.folio_hasta}]")
        if not permitir_vencido and self.esta_vencido(fecha_ref):
            raise ErrorCAF(
                f"El CAF autorizado el {self.fecha_autorizacion} venció el {self.fecha_vencimiento.isoformat()} "
                "(plazo máximo de 6 meses según Res. Ex. SII N° 58/2017)"
            )


def parsear_caf_xml(xml_bytes_o_str: bytes | str) -> CAFInfo:
    """Extrae <CAF>, <RSASK> y metadatos conservando intacto el bloque <CAF> original para el <TED>."""
    if isinstance(xml_bytes_o_str, bytes):
        texto = xml_bytes_o_str.decode("iso-8859-1")
    else:
        texto = xml_bytes_o_str
    m_caf = re.search(r"(<CAF\b[^>]*>.*?</CAF>)", texto, flags=re.S)
    if not m_caf:
        raise ErrorCAF("El archivo XML no contiene un bloque <CAF>...</CAF>")
    caf_original = m_caf.group(1)

    parser = etree.XMLParser(encoding="iso-8859-1")
    raiz = etree.fromstring(texto.encode("iso-8859-1"), parser=parser)
    re_txt = (raiz.findtext(".//DA/RE") or "").strip()
    rs_txt = (raiz.findtext(".//DA/RS") or "").strip()
    td_txt = (raiz.findtext(".//DA/TD") or "").strip()
    d_txt = (raiz.findtext(".//DA/RNG/D") or "").strip()
    h_txt = (raiz.findtext(".//DA/RNG/H") or "").strip()
    fa_txt = (raiz.findtext(".//DA/FA") or "").strip()
    idk_txt = (raiz.findtext(".//DA/IDK") or "100").strip()
    rsask = (raiz.findtext(".//RSASK") or "").strip()
    rsapubk = (raiz.findtext(".//RSAPUBK") or "").strip()

    if not all([re_txt, td_txt, d_txt, h_txt, fa_txt, rsask]):
        raise ErrorCAF("CAF incompleto: faltan etiquetas obligatorias (RE, TD, RNG/D, RNG/H, FA o RSASK)")

    # Verificar que el par de llaves del CAF funcione (Instructivo SII punto 1.4)
    llave_priv = cargar_llave_privada_caf(rsask, raiz)
    datos_prueba = b"<DD>prueba_caf_sii</DD>"
    firma = llave_priv.sign(datos_prueba, padding.PKCS1v15(), hashes.SHA1())
    llave_priv.public_key().verify(firma, datos_prueba, padding.PKCS1v15(), hashes.SHA1())

    return CAFInfo(
        rut_emisor=normalizar_rut(re_txt),
        razon_social=rs_txt,
        tipo_dte=int(td_txt),
        folio_desde=int(d_txt),
        folio_hasta=int(h_txt),
        fecha_autorizacion=fa_txt,
        caf_xml_original=caf_original,
        rsask_pem=rsask,
        rsapubk_pem=rsapubk,
        idk=int(idk_txt) if idk_txt.isdigit() else 100,
    )


def cargar_llave_privada_caf(rsask_pem: str, caf_node: Optional[etree._Element] = None) -> rsa.RSAPrivateKey:
    pem_limpio = rsask_pem.strip()
    if pem_limpio.startswith(":"):
        pem_limpio = pem_limpio[1:].strip()
    return serialization.load_pem_private_key(pem_limpio.encode("ascii"), password=None)


def generar_caf_prueba(
    rut_emisor: str = "76111111-6",
    razon_social: str = "EMPRESA DEMO SPA",
    tipo_dte: int = 33,
    folio_desde: int = 1,
    folio_hasta: int = 100,
    fecha_autorizacion: Optional[str] = None,
) -> tuple[str, CAFInfo]:
    """Genera un archivo XML <AUTORIZACION> sintético 100% válido para pruebas offline y tests unitarios."""
    rut_norm = normalizar_rut(rut_emisor)
    rs_limpia = limpiar_iso8859_1(razon_social, 40)
    fa = fecha_autorizacion or date.today().isoformat()

    key = rsa.generate_private_key(public_exponent=65537, key_size=1024)
    pub_nums = key.public_key().public_numbers()
    m_bytes = pub_nums.n.to_bytes((pub_nums.n.bit_length() + 7) // 8, "big")
    e_bytes = pub_nums.e.to_bytes((pub_nums.e.bit_length() + 7) // 8, "big")
    m_b64 = base64.b64encode(m_bytes).decode("ascii")
    e_b64 = base64.b64encode(e_bytes).decode("ascii")

    da_flat = (
        f"<DA><RE>{rut_norm}</RE><RS>{rs_limpia}</RS><TD>{int(tipo_dte)}</TD>"
        f"<RNG><D>{int(folio_desde)}</D><H>{int(folio_hasta)}</H></RNG>"
        f"<FA>{fa}</FA><RSAPK><M>{m_b64}</M><E>{e_b64}</E></RSAPK><IDK>100</IDK></DA>"
    )
    frma = base64.b64encode(key.sign(da_flat.encode("iso-8859-1"), padding.PKCS1v15(), hashes.SHA1())).decode("ascii")

    pem_priv = key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.TraditionalOpenSSL,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("ascii")
    pem_pub = key.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode("ascii")

    xml_autorizacion = (
        '<?xml version="1.0" encoding="ISO-8859-1"?>\n'
        '<AUTORIZACION>\n'
        '<CAF version="1.0">\n'
        '<DA>\n'
        f'<RE>{rut_norm}</RE>\n'
        f'<RS>{rs_limpia}</RS>\n'
        f'<TD>{int(tipo_dte)}</TD>\n'
        '<RNG>\n'
        f'<D>{int(folio_desde)}</D>\n'
        f'<H>{int(folio_hasta)}</H>\n'
        '</RNG>\n'
        f'<FA>{fa}</FA>\n'
        '<RSAPK>\n'
        f'<M>{m_b64}</M>\n'
        f'<E>{e_b64}</E>\n'
        '</RSAPK>\n'
        '<IDK>100</IDK>\n'
        '</DA>\n'
        f'<FRMA algoritmo="SHA1withRSA">{frma}</FRMA>\n'
        '</CAF>\n'
        f'<RSASK>{pem_priv}</RSASK>\n'
        f'<RSAPUBK>{pem_pub}</RSAPUBK>\n'
        '</AUTORIZACION>'
    )
    return xml_autorizacion, parsear_caf_xml(xml_autorizacion)


class AlmacenCAF:
    """Administrador transaccional SQLite de rangos CAF y asignación atómica de folios sin colisiones."""

    def __init__(self, db_path: str | Path):
        self.db_path = str(db_path)
        self._inicializar()

    def _conectar(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.db_path, timeout=15.0, isolation_level=None)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA foreign_keys=ON")
        return con

    def _inicializar(self) -> None:
        con = self._conectar()
        try:
            con.executescript(
                """
                CREATE TABLE IF NOT EXISTS caf_rangos (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    rut_emisor TEXT NOT NULL,
                    razon_social TEXT NOT NULL,
                    tipo_dte INTEGER NOT NULL,
                    folio_desde INTEGER NOT NULL,
                    folio_hasta INTEGER NOT NULL,
                    siguiente_folio INTEGER NOT NULL,
                    fecha_autorizacion TEXT NOT NULL,
                    caf_xml TEXT NOT NULL,
                    rsask_pem TEXT NOT NULL,
                    activo INTEGER NOT NULL DEFAULT 1,
                    creado_en TEXT NOT NULL,
                    UNIQUE(rut_emisor, tipo_dte, folio_desde, folio_hasta)
                );
                CREATE TABLE IF NOT EXISTS folios_emitidos (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    caf_id INTEGER NOT NULL REFERENCES caf_rangos(id),
                    rut_emisor TEXT NOT NULL,
                    tipo_dte INTEGER NOT NULL,
                    folio INTEGER NOT NULL,
                    rut_receptor TEXT NOT NULL,
                    monto_total INTEGER NOT NULL,
                    emitido_en TEXT NOT NULL,
                    UNIQUE(rut_emisor, tipo_dte, folio)
                );
                """
            )
        finally:
            con.close()

    def cargar_caf(self, xml_bytes_o_str: bytes | str, *, ambiente_esperado: Optional[str] = None) -> int:
        info = parsear_caf_xml(xml_bytes_o_str)
        if ambiente_esperado is not None:
            info.validar_ambiente(ambiente_esperado)
        con = self._conectar()
        try:
            con.execute("BEGIN IMMEDIATE")
            solapado = con.execute(
                """
                SELECT id, folio_desde, folio_hasta FROM caf_rangos
                WHERE rut_emisor = ? AND tipo_dte = ?
                  AND NOT (folio_hasta < ? OR folio_desde > ?)
                """,
                (info.rut_emisor, info.tipo_dte, info.folio_desde, info.folio_hasta),
            ).fetchone()
            if solapado:
                raise ErrorCAF(
                    f"El rango [{info.folio_desde}, {info.folio_hasta}] se solapa con el CAF #{solapado['id']} "
                    f"[{solapado['folio_desde']}, {solapado['folio_hasta']}]"
                )
            cur = con.execute(
                """
                INSERT INTO caf_rangos (
                    rut_emisor, razon_social, tipo_dte, folio_desde, folio_hasta,
                    siguiente_folio, fecha_autorizacion, caf_xml, rsask_pem, activo, creado_en
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                """,
                (
                    info.rut_emisor,
                    info.razon_social,
                    info.tipo_dte,
                    info.folio_desde,
                    info.folio_hasta,
                    info.folio_desde,
                    info.fecha_autorizacion,
                    info.caf_xml_original,
                    info.rsask_pem,
                    datetime.now().isoformat(timespec="seconds"),
                ),
            )
            con.execute("COMMIT")
            return int(cur.lastrowid)
        except Exception:
            con.execute("ROLLBACK")
            raise
        finally:
            con.close()

    def asignar_siguiente_folio(
        self,
        rut_emisor: str,
        tipo_dte: int,
        rut_receptor: str,
        monto_total: int,
        fecha_ref: Optional[date] = None,
        *,
        ambiente_esperado: Optional[str] = None,
    ) -> tuple[int, CAFInfo]:
        """Reserva atómicamente el próximo folio libre con BEGIN IMMEDIATE; falla si no hay stock o el CAF venció."""
        rut_norm = normalizar_rut(rut_emisor)
        rut_rec = normalizar_rut(rut_receptor)
        hoy = fecha_ref or date.today()
        con = self._conectar()
        try:
            con.execute("BEGIN IMMEDIATE")
            filas = con.execute(
                """
                SELECT * FROM caf_rangos
                WHERE rut_emisor = ? AND tipo_dte = ? AND activo = 1
                  AND siguiente_folio <= folio_hasta
                ORDER BY folio_desde ASC
                """,
                (rut_norm, int(tipo_dte)),
            ).fetchall()
            if not filas:
                raise ErrorCAF(f"No hay folios CAF disponibles para RUT {rut_norm} TipoDTE {tipo_dte}")

            elegido = None
            info_elegida = None
            for f in filas:
                m_idk = re.search(r"<IDK>\s*(\d+)\s*</IDK>", str(f["caf_xml"] or ""))
                idk_val = int(m_idk.group(1)) if m_idk else 100
                info = CAFInfo(
                    rut_emisor=f["rut_emisor"],
                    razon_social=f["razon_social"],
                    tipo_dte=f["tipo_dte"],
                    folio_desde=f["folio_desde"],
                    folio_hasta=f["folio_hasta"],
                    fecha_autorizacion=f["fecha_autorizacion"],
                    caf_xml_original=f["caf_xml"],
                    rsask_pem=f["rsask_pem"],
                    idk=idk_val,
                )
                if ambiente_esperado is not None:
                    info.validar_ambiente(ambiente_esperado)
                if not info.esta_vencido(hoy):
                    elegido = f
                    info_elegida = info
                    break
            if elegido is None or info_elegida is None:
                raise ErrorCAF(f"Todos los rangos CAF de TipoDTE {tipo_dte} para {rut_norm} están vencidos (>6 meses)")

            folio = int(elegido["siguiente_folio"])
            con.execute(
                "UPDATE caf_rangos SET siguiente_folio = siguiente_folio + 1 WHERE id = ?",
                (elegido["id"],),
            )
            con.execute(
                """
                INSERT INTO folios_emitidos (caf_id, rut_emisor, tipo_dte, folio, rut_receptor, monto_total, emitido_en)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    elegido["id"],
                    rut_norm,
                    int(tipo_dte),
                    folio,
                    rut_rec,
                    int(monto_total),
                    datetime.now().isoformat(timespec="seconds"),
                ),
            )
            con.execute("COMMIT")
            return folio, info_elegida
        except Exception:
            con.execute("ROLLBACK")
            raise
        finally:
            con.close()

    def estado_stock(self, rut_emisor: str, tipo_dte: int, fecha_ref: Optional[date] = None) -> dict:
        rut_norm = normalizar_rut(rut_emisor)
        hoy = fecha_ref or date.today()
        con = self._conectar()
        try:
            filas = con.execute(
                "SELECT * FROM caf_rangos WHERE rut_emisor = ? AND tipo_dte = ? AND activo = 1 ORDER BY folio_desde ASC",
                (rut_norm, int(tipo_dte)),
            ).fetchall()
        finally:
            con.close()
        disponibles = 0
        vencidos = 0
        for f in filas:
            restantes = max(0, int(f["folio_hasta"]) - int(f["siguiente_folio"]) + 1)
            f_venc = date.fromisoformat(f["fecha_autorizacion"]) + timedelta(days=VIGENCIA_CAF_DIAS)
            if hoy > f_venc:
                vencidos += restantes
            else:
                disponibles += restantes
        return {
            "rut_emisor": rut_norm,
            "tipo_dte": int(tipo_dte),
            "folios_disponibles": disponibles,
            "folios_vencidos_sin_uso": vencidos,
            "alerta_stock_bajo": disponibles < 10,
        }

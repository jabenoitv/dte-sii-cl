"""Reporte de Ventas Diarias (RVD, ex-RCOF) de boleta electrónica: <ConsumoFolios> + firma + validación XSD.

El RVD es el resumen diario obligatorio de folios de boleta (tipos 39/41, y 61 nota de crédito) que el
emisor envía al SII. Usa el esquema oficial ConsumoFolio_v10.xsd. Este módulo arma el reporte offline y lo
firma reutilizando la firma XMLDSig ya certificada (sobre <DocumentoConsumoFolios>). El envío al SII es el
paso supervisado (fuera de este módulo).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Optional

from .boleta import BoletaElectronica
from .firma import CertFirma, _construir_signature_xml
from .modelos import ErrorValidacionDTE, normalizar_rut
from .xml_dte import ErrorDTE, _fmt_dec

# Tipos aceptados en el RVD según ConsumoFolio_v10.xsd (TipoConsumoType).
TIPOS_RVD_VALIDOS = {39, 41, 61}

# Resolución Exenta SII N° 53 (2022): desde el 01-08-2022 se elimina la obligación de enviar
# el Reporte de Consumo de Folios / RVD (<ConsumoFolios>) para Boletas Electrónicas (39/41).
# Enviarlo con FchInicio >= 2022-08-01 provoca Reparo SII código 250.
FECHA_FIN_OBLIGACION_RVD = "2022-08-01"


def rvd_es_obligatorio(fecha: str | date) -> bool:
    """Retorna True solo para fechas previas al 2022-08-01 (Res. Ex. SII N° 53/2022)."""
    if isinstance(fecha, date):
        f_iso = fecha.isoformat()
    else:
        f_iso = str(fecha or "").strip()[:10]
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", f_iso):
        raise ErrorValidacionDTE(f"Fecha RVD inválida '{fecha}' (se esperaba YYYY-MM-DD)")
    return f_iso < FECHA_FIN_OBLIGACION_RVD


@dataclass
class ResumenConsumo:
    """Resumen de un tipo de documento dentro del RVD (montos del día + folios emitidos/anulados/utilizados)."""
    tipo_documento: int
    folios_emitidos: int
    mnt_total: int
    mnt_neto: int = 0
    mnt_iva: int = 0
    tasa_iva: float = 0.0
    mnt_exento: int = 0
    folios_anulados: int = 0
    folios_utilizados: Optional[int] = None
    rangos_utilizados: list[tuple[int, int]] = field(default_factory=list)
    rangos_anulados: list[tuple[int, int]] = field(default_factory=list)

    def __post_init__(self):
        self.tipo_documento = int(self.tipo_documento)
        if self.tipo_documento not in TIPOS_RVD_VALIDOS:
            raise ErrorValidacionDTE(
                f"TipoDocumento {self.tipo_documento} inválido en RVD (válidos: {sorted(TIPOS_RVD_VALIDOS)})"
            )
        if self.folios_utilizados is None:
            self.folios_utilizados = int(self.folios_emitidos) + int(self.folios_anulados)


def _rangos_contiguos(folios: list[int]) -> list[tuple[int, int]]:
    """Agrupa una lista de folios en tramos contiguos [inicial, final]. [1,2,3,7,8] -> [(1,3),(7,8)]."""
    if not folios:
        return []
    ordenados = sorted(set(int(f) for f in folios))
    rangos: list[tuple[int, int]] = []
    ini = prev = ordenados[0]
    for f in ordenados[1:]:
        if f == prev + 1:
            prev = f
        else:
            rangos.append((ini, prev))
            ini = prev = f
    rangos.append((ini, prev))
    return rangos


def resumir_boletas(
    boletas: list[BoletaElectronica],
    folios_anulados_por_tipo: Optional[dict[int, list[int]]] = None,
) -> list[ResumenConsumo]:
    """Agrupa las boletas emitidas del día por tipo y calcula montos, conteos y rangos de folios utilizados."""
    anulados = folios_anulados_por_tipo or {}
    por_tipo: dict[int, list[BoletaElectronica]] = {}
    for b in boletas:
        por_tipo.setdefault(int(b.tipo_dte), []).append(b)

    resumenes: list[ResumenConsumo] = []
    for tipo in sorted(por_tipo):
        grupo = por_tipo[tipo]
        neto = iva = exento = total = 0
        tasa = 0.0
        folios: list[int] = []
        for b in grupo:
            t = b.calcular_totales()
            neto += int(t["MntNeto"])
            iva += int(t["IVA"])
            exento += int(t["MntExe"])
            total += int(t["MntTotal"])
            if int(t["IVA"]) > 0:
                tasa = b.tasa_iva
            folios.append(int(b.folio))

        folios_anul = anulados.get(tipo, [])
        resumenes.append(
            ResumenConsumo(
                tipo_documento=tipo,
                folios_emitidos=len(grupo),
                mnt_total=total,
                mnt_neto=neto,
                mnt_iva=iva,
                tasa_iva=tasa,
                mnt_exento=exento,
                folios_anulados=len(folios_anul),
                rangos_utilizados=_rangos_contiguos(folios),
                rangos_anulados=_rangos_contiguos(folios_anul),
            )
        )
    return resumenes


def firmar_consumo_folios_xml(xml_sin_firma: str, cert: CertFirma) -> str:
    """Firma un <ConsumoFolios version="1.0"> sobre su hijo <DocumentoConsumoFolios ID="...">."""
    s = xml_sin_firma.strip()
    m = re.search(r"(<DocumentoConsumoFolios\b[^>]*>.*?</DocumentoConsumoFolios>)", s, flags=re.S)
    if not m:
        raise ErrorDTE("El XML no contiene un bloque <DocumentoConsumoFolios>...</DocumentoConsumoFolios>")
    frag = m.group(1)
    m_id = re.search(r'\bID="([^"]+)"', frag[:160])
    doc_id = m_id.group(1) if m_id else "RVD"
    # El nodo firmado hereda xmlns:xsi de la raíz <ConsumoFolios>: su C14N debe incluirlo (igual que <SetDTE>).
    tiene_xsi = "http://www.w3.org/2001/XMLSchema-instance" in s[:300]
    sig = _construir_signature_xml(frag, "DocumentoConsumoFolios", doc_id, cert, incluir_xmlns_xsi=tiene_xsi)
    idx = s.rfind("</ConsumoFolios>")
    if idx < 0:
        raise ErrorDTE("El XML no cierra con </ConsumoFolios>")
    return s[:idx] + sig + "</ConsumoFolios>"


def construir_consumo_folios(
    resumenes: list[ResumenConsumo],
    rut_emisor: str,
    rut_envia: str,
    fecha: str,
    fch_resol: str = "2026-11-18",
    nro_resol: int = 0,
    sec_envio: int = 1,
    correlativo: Optional[int] = None,
    fecha_final: Optional[str] = None,
    cert: Optional[CertFirma] = None,
    timestamp_firma: Optional[str] = None,
    doc_id: str = "RVD",
) -> str:
    """Construye el XML <ConsumoFolios version="1.0"> (RVD) del día y, si se pasa cert, lo firma."""
    if not resumenes:
        raise ErrorDTE("construir_consumo_folios requiere al menos un Resumen")
    if len(resumenes) > 3:
        raise ErrorDTE("El RVD admite como máximo 3 resúmenes (tipos 39, 41, 61)")
    rut_emisor, rut_envia = normalizar_rut(rut_emisor), normalizar_rut(rut_envia)
    tms = timestamp_firma or datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
    fch_final = fecha_final or fecha

    lineas: list[str] = []
    lineas.append('<?xml version="1.0" encoding="ISO-8859-1"?>')
    lineas.append('<ConsumoFolios xmlns="http://www.sii.cl/SiiDte" '
                  'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
                  'xsi:schemaLocation="http://www.sii.cl/SiiDte ConsumoFolio_v10.xsd" '
                  'version="1.0">')
    lineas.append(f'<DocumentoConsumoFolios ID="{doc_id}">')

    # Carátula
    lineas.append('<Caratula version="1.0">')
    lineas.append(f"<RutEmisor>{rut_emisor}</RutEmisor>")
    lineas.append(f"<RutEnvia>{rut_envia}</RutEnvia>")
    lineas.append(f"<FchResol>{fch_resol}</FchResol>")
    lineas.append(f"<NroResol>{int(nro_resol)}</NroResol>")
    lineas.append(f"<FchInicio>{fecha}</FchInicio>")
    lineas.append(f"<FchFinal>{fch_final}</FchFinal>")
    if correlativo is not None:
        lineas.append(f"<Correlativo>{int(correlativo)}</Correlativo>")
    lineas.append(f"<SecEnvio>{int(sec_envio)}</SecEnvio>")
    lineas.append(f"<TmstFirmaEnv>{tms}</TmstFirmaEnv>")
    lineas.append("</Caratula>")

    # Resúmenes (1..3)
    for r in resumenes:
        lineas.append("<Resumen>")
        lineas.append(f"<TipoDocumento>{r.tipo_documento}</TipoDocumento>")
        if r.mnt_neto > 0:
            lineas.append(f"<MntNeto>{int(r.mnt_neto)}</MntNeto>")
        if r.mnt_iva > 0:
            lineas.append(f"<MntIva>{int(r.mnt_iva)}</MntIva>")
        if r.tasa_iva and r.mnt_iva > 0:
            lineas.append(f"<TasaIVA>{_fmt_dec(r.tasa_iva)}</TasaIVA>")
        if r.mnt_exento > 0:
            lineas.append(f"<MntExento>{int(r.mnt_exento)}</MntExento>")
        lineas.append(f"<MntTotal>{int(r.mnt_total)}</MntTotal>")
        lineas.append(f"<FoliosEmitidos>{int(r.folios_emitidos)}</FoliosEmitidos>")
        lineas.append(f"<FoliosAnulados>{int(r.folios_anulados)}</FoliosAnulados>")
        lineas.append(f"<FoliosUtilizados>{int(r.folios_utilizados or 0)}</FoliosUtilizados>")
        for ini, fin in r.rangos_utilizados:
            lineas.append("<RangoUtilizados>")
            lineas.append(f"<Inicial>{int(ini)}</Inicial>")
            lineas.append(f"<Final>{int(fin)}</Final>")
            lineas.append("</RangoUtilizados>")
        for ini, fin in r.rangos_anulados:
            lineas.append("<RangoAnulados>")
            lineas.append(f"<Inicial>{int(ini)}</Inicial>")
            lineas.append(f"<Final>{int(fin)}</Final>")
            lineas.append("</RangoAnulados>")
        lineas.append("</Resumen>")

    lineas.append("</DocumentoConsumoFolios>")
    lineas.append("</ConsumoFolios>")

    xml_rvd = "\n".join(lineas)
    if cert is not None:
        xml_rvd = firmar_consumo_folios_xml(xml_rvd, cert)
    return xml_rvd


def construir_rvd_desde_boletas(
    boletas: list[BoletaElectronica],
    rut_emisor: str,
    rut_envia: str,
    fecha: str,
    fch_resol: str = "2026-11-18",
    nro_resol: int = 0,
    sec_envio: int = 1,
    folios_anulados_por_tipo: Optional[dict[int, list[int]]] = None,
    cert: Optional[CertFirma] = None,
    timestamp_firma: Optional[str] = None,
) -> str:
    """Atajo: resume las boletas del día y construye el <ConsumoFolios> (RVD) listo para firmar."""
    resumenes = resumir_boletas(boletas, folios_anulados_por_tipo=folios_anulados_por_tipo)
    return construir_consumo_folios(
        resumenes,
        rut_emisor=rut_emisor,
        rut_envia=rut_envia,
        fecha=fecha,
        fch_resol=fch_resol,
        nro_resol=nro_resol,
        sec_envio=sec_envio,
        cert=cert,
        timestamp_firma=timestamp_firma,
    )

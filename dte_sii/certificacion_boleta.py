"""Scaffolding de certificación de Boleta Electrónica en Maullín (F5) — OFFLINE, sin enviar.

Flujo oficial (SII, "Guía emitir boleta de servicio" / proceso de certificación):
  1. El representante legal SOLICITA el set de pruebas (el SII entrega los datos de los casos).
  2. Se descarga un CAF de boleta de certificación (p.ej. 5 folios).
  3. Se construyen las boletas del set, se empaquetan en <EnvioBOLETA> y se SUBEN a certificación.
  4. Se sube el RVD / consumo de folios (ConsumoFolios) del set.
  5. Se pide revisión con el Track ID.

Este módulo prepara los pasos 2–4 OFFLINE: arma las boletas del set, el <EnvioBOLETA> y el RVD,
y los valida contra los XSD oficiales. NO toca el SII ni envía nada: ese es el paso supervisado.

OJO: los datos de los casos los entrega el SII por emisor; este builder reutiliza el parser genérico de
set `.txt` y asume detalle BRUTO con IndServicio=3 (estructura con la que se certifica boleta). El archivo
real de set y el CAF de boleta deben validarse cuando Javier los tenga.
"""
from __future__ import annotations

from datetime import date
import re
from typing import Optional

from .boleta import (
    BoletaElectronica,
    ReceptorBoleta,
    ReferenciaBoleta,
    construir_boleta,
    construir_envio_boleta,
)
from .caf import CAFInfo
from .certificacion import parsear_set_pruebas_txt
from .firma import CertFirma
from .modelos import EmisorDTE, ItemDetalle
from .rvd import FECHA_FIN_OBLIGACION_RVD, construir_rvd_desde_boletas, rvd_es_obligatorio
from .xml_dte import ErrorDTE, validar_contra_xsd

# Glosas del set de boleta -> tipo DTE. El SII rotula las boletas de distintas formas; se cubren las usuales.
MAPA_TIPOS_SET_BOLETA = {
    "BOLETA ELECTRONICA": 39,
    "BOLETA AFECTA ELECTRONICA": 39,
    "BOLETA DE VENTAS Y SERVICIOS": 39,
    "BOLETA EXENTA ELECTRONICA": 41,
    "BOLETA NO AFECTA O EXENTA ELECTRONICA": 41,
    "BOLETA EXENTA": 41,
}


def _parsear_set_boleta_oficial_txt(contenido_txt: str) -> list[tuple[str, int, list[dict[str, str]], list[str]]]:
    """Parsea el formato oficial real del SII `Set Prueba BE.txt` (`CASO-1`..`CASO-5`, sin línea DOCUMENTO)."""
    texto = (contenido_txt or "").replace("\r\n", "\n").replace("\r", "\n")
    tipo_defecto = 41 if "BOLETA EXENTA" in texto.upper()[:300] else 39
    bloques = re.split(r"(?=^CASO-\w+)", texto, flags=re.M | re.I)
    resultados: list[tuple[str, int, list[dict[str, str]], list[str]]] = []

    for bloque in bloques:
        lineas_raw = [ln.strip() for ln in bloque.splitlines()]
        lineas = [ln for ln in lineas_raw if ln and not re.fullmatch(r"[=-]+", ln)]
        if not lineas:
            continue
        m_hdr = re.match(r"^(CASO-\w+)", lineas[0], flags=re.I)
        if not m_hdr:
            continue
        etiqueta_caso = m_hdr.group(1).upper()
        items_crudos: list[dict[str, str]] = []
        observaciones: list[str] = []

        idx = 1
        while idx < len(lineas):
            ln = lineas[idx]
            up = ln.upper()
            if up.startswith("OBSERVACIONES GENERALES"):
                break
            if up.startswith("OBSERVACION"):
                observaciones.append(ln)
                idx += 1
            elif up.startswith("ITEM"):
                encabezados = [h.strip().upper() for h in re.split(r"\t+|\s{2,}", ln) if h.strip()]
                idx += 1
                while idx < len(lineas):
                    fila = lineas[idx]
                    fup = fila.upper()
                    if fup.startswith(("OBSERVACION", "OBSERVACIONES", "CASO", "DEBE REFERENCIAR")):
                        break
                    cols = [c.strip() for c in re.split(r"\t+|\s{2,}", fila) if c.strip()]
                    if len(cols) >= 2:
                        registro: dict[str, str] = {}
                        for pos, col_val in enumerate(cols):
                            clave = encabezados[pos] if pos < len(encabezados) else f"COL_{pos}"
                            registro[clave] = col_val
                        items_crudos.append(registro)
                    idx += 1
            else:
                idx += 1

        resultados.append((etiqueta_caso, tipo_defecto, items_crudos, observaciones))
    return resultados


def _aplicar_observaciones_boleta(items: list[ItemDetalle], observaciones: list[str]) -> None:
    """Aplica reglas de OBSERVACION del set SII (unidad de medida en Kg, ítems exentos explícitos)."""
    texto_obs = " ".join(observaciones)
    if not texto_obs:
        return
    m_unid = re.search(r"Unidad de medida en\s+([A-Za-z0-9./]+)", texto_obs, flags=re.I)
    if m_unid:
        unid = m_unid.group(1).rstrip(".")
        for it in items:
            if not it.unidad:
                it.unidad = unid
    for m_ex in re.finditer(r"item\s+(\d+)\s+es\s+un\s+(?:servicio|bien|producto)?\s*exento", texto_obs, flags=re.I):
        pos = int(m_ex.group(1)) - 1
        if 0 <= pos < len(items):
            items[pos].exento = True


def _valor_precio_crudo(crudo: dict[str, str]) -> str:
    for clave in (
        "PRECIO UNITARIO CON IVA",
        "PRECIO UNITARIO",
        "VALOR UNITARIO",
        "MONTO",
        "VALOR",
    ):
        val = crudo.get(clave)
        if val:
            return val.replace(".", "").replace(",", ".").strip()
    return ""


def construir_boletas_set_pruebas(
    contenido_txt: str,
    emisor: EmisorDTE,
    folios_iniciales: dict[int, int],
    ind_servicio: int = 3,
    receptor: Optional[ReceptorBoleta] = None,
    fecha_emision: Optional[str] = None,
) -> list[BoletaElectronica]:
    """Construye las `BoletaElectronica` del set de pruebas (39/41) a partir del `.txt` del SII.

    Soporta tanto el formato oficial descargado desde `certBolElectDteInternet` (`CASO-1`..`CASO-5`,
    `Precio Unitario con IVA` + líneas `OBSERVACION:`) como el formato tabular con `DOCUMENTO`.
    Detalle en montos BRUTOS (IVA incluido). Receptor por defecto: consumidor final (66666666-6).
    """
    rec = receptor or ReceptorBoleta()
    f_emis = fecha_emision or date.today().isoformat()
    folios = dict(folios_iniciales)
    boletas: list[BoletaElectronica] = []

    casos_oficiales = _parsear_set_boleta_oficial_txt(contenido_txt)
    if casos_oficiales:
        entradas: list[tuple[str, int, list[dict[str, str]], list[str]]] = casos_oficiales
    else:
        casos = parsear_set_pruebas_txt(contenido_txt, mapa_tipos=MAPA_TIPOS_SET_BOLETA)
        entradas = [(f"CASO-{c.codigo_caso}", c.tipo_dte, c.items_crudos, []) for c in casos]

    for etiqueta_caso, td, items_crudos, observaciones in entradas:
        if td not in (39, 41):
            raise ErrorDTE(
                f"{etiqueta_caso}: tipo {td} no soportado por este scaffolding de boleta (solo 39/41)"
            )
        folio_actual = int(folios.get(td, 1))
        folios[td] = folio_actual + 1

        items: list[ItemDetalle] = []
        for crudo in items_crudos:
            nombre = crudo.get("ITEM", "ITEM")
            cant_str = crudo.get("CANTIDAD", "")
            prc_str = _valor_precio_crudo(crudo)
            unidad = crudo.get("UNIDAD MEDIDA", "")
            desc_str = crudo.get("DESCUENTO ITEM", "").replace("%", "").strip()
            es_exento = td == 41 or "EXENTO" in nombre.upper()

            items.append(
                ItemDetalle(
                    nombre=nombre,
                    cantidad=float(cant_str) if cant_str else 1.0,
                    precio_unitario=float(prc_str) if prc_str else 0.0,
                    monto_item=0 if not prc_str else None,
                    unidad=unidad,
                    exento=es_exento,
                    descuento_pct=float(desc_str) if desc_str else 0.0,
                )
            )
        if not items:
            items = [ItemDetalle(nombre=etiqueta_caso, cantidad=1, precio_unitario=1000, exento=(td == 41))]
        _aplicar_observaciones_boleta(items, observaciones)

        boletas.append(
            BoletaElectronica(
                tipo_dte=td,
                folio=folio_actual,
                fecha_emision=f_emis,
                emisor=emisor,
                items=items,
                receptor=rec,
                ind_servicio=ind_servicio,
                referencias=[ReferenciaBoleta(cod_ref="SET", razon_ref=etiqueta_caso)],
            )
        )
    return boletas


def construir_envio_set_boleta(
    contenido_txt: str,
    emisor: EmisorDTE,
    cafs_por_tipo: dict[int, CAFInfo],
    cert: CertFirma,
    rut_envia: str,
    folios_iniciales: Optional[dict[int, int]] = None,
    ind_servicio: int = 3,
    receptor: Optional[ReceptorBoleta] = None,
    fecha_emision: Optional[str] = None,
    fch_resol: Optional[str] = None,
    nro_resol: int = 0,
) -> tuple[list[BoletaElectronica], list[str], str]:
    """Genera las boletas del set, las timbra, firma y empaqueta en un <EnvioBOLETA> listo para subir a Maullín."""
    folios_init = folios_iniciales or {td: caf.folio_desde for td, caf in cafs_por_tipo.items()}
    boletas = construir_boletas_set_pruebas(
        contenido_txt=contenido_txt,
        emisor=emisor,
        folios_iniciales=folios_init,
        ind_servicio=ind_servicio,
        receptor=receptor,
        fecha_emision=fecha_emision,
    )
    dtes_xml: list[str] = []
    for b in boletas:
        if b.tipo_dte not in cafs_por_tipo:
            raise ErrorDTE(f"Falta CAF para el TipoDTE {b.tipo_dte} requerido por el Set de Pruebas de boleta")
        dtes_xml.append(construir_boleta(b, cafs_por_tipo[b.tipo_dte], cert=cert))

    envio_xml = construir_envio_boleta(
        dtes_xml,
        rut_emisor=emisor.rut,
        rut_envia=rut_envia,
        fch_resol=fch_resol or (fecha_emision or date.today().isoformat()),
        nro_resol=nro_resol,
        cert=cert,
    )
    return boletas, dtes_xml, envio_xml


def empaquetar_certificacion_boleta(
    contenido_txt: str,
    emisor: EmisorDTE,
    cafs_por_tipo: dict[int, CAFInfo],
    cert: CertFirma,
    rut_envia: str,
    fecha_emision: Optional[str] = None,
    fch_resol: Optional[str] = None,
    nro_resol: int = 0,
    sec_envio: int = 1,
    validar: bool = True,
    incluir_rvd: Optional[bool] = None,
) -> dict[str, object]:
    """Arma el paquete OFFLINE de certificación de boleta: <EnvioBOLETA> del set (+ RVD solo si corresponde).

    Desde el `2022-08-01` (Res. Ex. SII N° 53/2022), el envío de `<ConsumoFolios>` (RVD) NO es obligatorio
    y subirlo a Maullín/Palena genera el Reparo SII `250` (`FOLMAIL..._REPARO.txt`). Por ello, cuando
    `incluir_rvd` es `None` (por defecto), solo se genera `rvd_xml` si `fecha_emision < '2022-08-01'`.
    Pase `incluir_rvd=True` únicamente para pruebas offline explícitas de esquema `ConsumoFolio_v10.xsd`.
    """
    f_emis = fecha_emision or date.today().isoformat()
    generar_rvd = rvd_es_obligatorio(f_emis) if incluir_rvd is None else bool(incluir_rvd)
    boletas, dtes_xml, envio_xml = construir_envio_set_boleta(
        contenido_txt=contenido_txt,
        emisor=emisor,
        cafs_por_tipo=cafs_por_tipo,
        cert=cert,
        rut_envia=rut_envia,
        fecha_emision=f_emis,
        fch_resol=fch_resol,
        nro_resol=nro_resol,
    )
    rvd_xml: Optional[str] = None
    rvd_motivo = ""
    if generar_rvd:
        rvd_xml = construir_rvd_desde_boletas(
            boletas,
            rut_emisor=emisor.rut,
            rut_envia=rut_envia,
            fecha=f_emis,
            fch_resol=fch_resol or f_emis,
            nro_resol=nro_resol,
            sec_envio=sec_envio,
            cert=cert,
        )
    else:
        rvd_motivo = (
            f"Omitido por Res. Ex. SII N° 53/2022: RVD (<ConsumoFolios>) no es obligatorio desde "
            f"{FECHA_FIN_OBLIGACION_RVD} (evita Reparo SII 250)."
        )

    if validar:
        ok_env, err_env = validar_contra_xsd(envio_xml, "EnvioBOLETA_v11.xsd")
        if not ok_env:
            raise ErrorDTE(f"EnvioBOLETA del set no valida contra XSD: {err_env}")
        if rvd_xml is not None:
            ok_rvd, err_rvd = validar_contra_xsd(rvd_xml, "ConsumoFolio_v10.xsd")
            if not ok_rvd:
                raise ErrorDTE(f"RVD del set no valida contra XSD: {err_rvd}")

    return {
        "boletas": boletas,
        "envio_boleta_xml": envio_xml,
        "rvd_xml": rvd_xml,
        "rvd_omitido": rvd_xml is None,
        "rvd_motivo": rvd_motivo,
        "n_boletas": len(boletas),
    }

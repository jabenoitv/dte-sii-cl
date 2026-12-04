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
from typing import Optional

from .boleta import BoletaElectronica, ReceptorBoleta, construir_boleta, construir_envio_boleta
from .caf import CAFInfo
from .certificacion import parsear_set_pruebas_txt
from .firma import CertFirma
from .modelos import EmisorDTE, ItemDetalle
from .rvd import construir_rvd_desde_boletas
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


def construir_boletas_set_pruebas(
    contenido_txt: str,
    emisor: EmisorDTE,
    folios_iniciales: dict[int, int],
    ind_servicio: int = 3,
    receptor: Optional[ReceptorBoleta] = None,
    fecha_emision: Optional[str] = None,
) -> list[BoletaElectronica]:
    """Construye las `BoletaElectronica` del set de pruebas (39/41) a partir del `.txt` del SII.

    Detalle en montos BRUTOS (IVA incluido). Receptor por defecto: consumidor final (66666666-6).
    """
    casos = parsear_set_pruebas_txt(contenido_txt, mapa_tipos=MAPA_TIPOS_SET_BOLETA)
    rec = receptor or ReceptorBoleta()
    f_emis = fecha_emision or date.today().isoformat()
    folios = dict(folios_iniciales)
    boletas: list[BoletaElectronica] = []

    for c in casos:
        td = c.tipo_dte
        if td not in (39, 41):
            raise ErrorDTE(
                f"CASO {c.codigo_caso}: tipo {td} no soportado por este scaffolding de boleta (solo 39/41)"
            )
        folio_actual = int(folios.get(td, 1))
        folios[td] = folio_actual + 1

        items: list[ItemDetalle] = []
        for crudo in c.items_crudos:
            nombre = crudo.get("ITEM", "ITEM")
            cant_str = crudo.get("CANTIDAD", "")
            prc_str = (
                crudo.get("PRECIO UNITARIO")
                or crudo.get("VALOR UNITARIO")
                or crudo.get("MONTO")
                or crudo.get("VALOR")
                or ""
            )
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
            items = [ItemDetalle(nombre=f"CASO {c.codigo_caso}", cantidad=1, precio_unitario=1000, exento=(td == 41))]

        boletas.append(
            BoletaElectronica(
                tipo_dte=td,
                folio=folio_actual,
                fecha_emision=f_emis,
                emisor=emisor,
                items=items,
                receptor=rec,
                ind_servicio=ind_servicio,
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
) -> dict[str, object]:
    """Arma el paquete OFFLINE de certificación de boleta: <EnvioBOLETA> del set + RVD, validados contra XSD.

    NO envía nada al SII. Devuelve los XML listos para que Javier los suba manualmente (o para F3/F4-envío
    supervisado). Si `validar`, exige que ambos validen contra sus XSD oficiales.
    """
    f_emis = fecha_emision or date.today().isoformat()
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

    if validar:
        ok_env, err_env = validar_contra_xsd(envio_xml, "EnvioBOLETA_v11.xsd")
        if not ok_env:
            raise ErrorDTE(f"EnvioBOLETA del set no valida contra XSD: {err_env}")
        ok_rvd, err_rvd = validar_contra_xsd(rvd_xml, "ConsumoFolio_v10.xsd")
        if not ok_rvd:
            raise ErrorDTE(f"RVD del set no valida contra XSD: {err_rvd}")

    return {
        "boletas": boletas,
        "envio_boleta_xml": envio_xml,
        "rvd_xml": rvd_xml,
        "n_boletas": len(boletas),
    }

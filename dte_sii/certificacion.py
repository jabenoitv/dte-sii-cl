"""Fase F3 — Automatizador de Certificación SII (Maullín):
1. `parsear_set_pruebas_txt` y `construir_documentos_set_pruebas`: lee cualquier archivo `.txt` de Set de Pruebas del SII
   (Set Básico 33/56/61, Set Factura Exenta 34/56/61, Set Guía de Despacho 52), resuelve referencias cruzadas entre casos
   (`ANULA`, `CORRIGE GIRO`, `MODIFICA MONTO`, `DEVOLUCION DE MERCADERIAS`), agrega la referencia obligatoria `SET` (`CASO XXXXX-Y`)
   y genera los `DocumentoDTE` y el `<EnvioDTE>` firmado listos para subir a Maullín.
2. `procesar_envio_intercambio_recibido`: recibe el XML `<EnvioDTE>` de prueba que entrega el SII en la Etapa 3 (Intercambio),
   verifica su estructura y genera automáticamente los 3 archivos XML firmados exigidos por `https://www4.sii.cl/pfeInternet`:
   - `RecepcionDTE.xml` (`<RespuestaDTE>` con `<RecepcionEnvio>`)
   - `EnvioRecibos.xml` (`<EnvioRecibos>` con `<Recibo>` Ley 19.983)
   - `ResultadoDTE.xml` (`<RespuestaDTE>` con `<ResultadoDTE>`)
3. `generar_documentos_simulacion`: genera un set de documentos reales de simulación (Etapa 2) para el giro de la empresa
   postulante (Facturas 33, Notas de Crédito 61 y Notas de Débito 56).
"""
from __future__ import annotations

import copy
import re
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Optional

from .caf import CAFInfo
from .firma import CertFirma, _parse_iso
from .intercambio import (
    DetalleRecepcionDTE,
    RecepcionEnvioDTE,
    ReciboMercaderiaDTE,
    ResultadoComercialDTE,
    construir_envio_recibos,
    construir_respuesta_envio,
)
from .modelos import (
    DatosTransporte,
    DescuentoRecargoGlobal,
    DocumentoDTE,
    EmisorDTE,
    ItemDetalle,
    ReceptorDTE,
    ReferenciaDTE,
    normalizar_rut,
)
from .xml_dte import construir_dte, construir_envio_dte, validar_contra_xsd

MAPA_TIPOS_SET = {
    "FACTURA ELECTRONICA": 33,
    "FACTURA NO AFECTA O EXENTA ELECTRONICA": 34,
    "GUIA DE DESPACHO": 52,
    "NOTA DE DEBITO ELECTRONICA": 56,
    "NOTA DE CREDITO ELECTRONICA": 61,
}

MAPA_IND_TRASLADO = {
    "VENTA": 1,
    "VENTAS POR EFECTUAR": 2,
    "CONSIGNACIONES": 3,
    "ENTREGA GRATUITA": 4,
    "TRASLADO INTERNO": 5,
    "TRASLADO DE MATERIALES ENTRE BODEGAS DE LA EMPRESA": 5,
    "OTROS TRASLADOS NO VENTA": 6,
    "GUIA DE DEVOLUCION": 7,
}

MAPA_TIPO_DESPACHO = {
    "CLIENTE": 1,
    "POR CUENTA DEL RECEPTOR": 1,
    "EMISOR DEL DOCUMENTO AL LOCAL DEL CLIENTE": 2,
    "POR CUENTA DEL EMISOR A INSTALACIONES DEL CLIENTE": 2,
    "A OTRAS INSTALACIONES": 3,
}

RECEPTOR_PRUEBA_SII = ReceptorDTE(
    rut="60.803.000-K",
    razon_social="SERVICIO DE IMPUESTOS INTERNOS",
    giro="ADMINISTRACION PUBLICA Y TRIBUTARIA",
    direccion="TEATINOS 120",
    comuna="SANTIAGO",
    ciudad="SANTIAGO",
)


@dataclass
class CasoSetPruebas:
    codigo_caso: str
    tipo_documento_glosa: str
    tipo_dte: int
    motivo_traslado: str = ""
    traslado_por: str = ""
    caso_referenciado: str = ""
    razon_referencia: str = ""
    items_crudos: list[dict[str, str]] = field(default_factory=list)
    descuento_global_pct: float = 0.0


def parsear_set_pruebas_txt(
    contenido_txt: str,
    mapa_tipos: Optional[dict[str, int]] = None,
) -> list[CasoSetPruebas]:
    """Parsea el archivo `.txt` de un Set de Pruebas del SII y devuelve la lista ordenada de `CasoSetPruebas`.

    `mapa_tipos` permite reconocer glosas de otros sets (p.ej. boleta 39/41); por defecto usa el de factura.
    """
    mapa = mapa_tipos or MAPA_TIPOS_SET
    texto = (contenido_txt or "").replace("\r\n", "\n").replace("\r", "\n")
    bloques = re.split(r"(?=^CASO\s+[\w-]+)", texto, flags=re.M)
    casos: list[CasoSetPruebas] = []

    for bloque in bloques:
        lineas_brutas = [ln.strip() for ln in bloque.splitlines()]
        lineas = [ln for ln in lineas_brutas if ln and not re.fullmatch(r"=+", ln)]
        if not lineas or not lineas[0].upper().startswith("CASO"):
            continue

        m_caso = re.search(r"CASO\s+([\w-]+)", lineas[0], flags=re.I)
        if not m_caso:
            continue
        codigo_caso = m_caso.group(1).strip()

        tipo_glosa = ""
        motivo = ""
        traslado_por = ""
        caso_ref = ""
        razon_ref = ""
        descuento_global = 0.0
        items_crudos: list[dict[str, str]] = []

        idx = 1
        while idx < len(lineas):
            ln = lineas[idx]
            up = ln.upper()
            if up.startswith("DOCUMENTO"):
                partes = re.split(r"\t+|\s{2,}", ln, maxsplit=1)
                tipo_glosa = partes[1].strip().upper() if len(partes) > 1 else ""
                idx += 1
            elif up.startswith("MOTIVO"):
                partes = re.split(r":|\t+", ln, maxsplit=1)
                motivo = partes[1].strip().upper() if len(partes) > 1 else ""
                idx += 1
            elif up.startswith("TRASLADO POR"):
                partes = re.split(r":|\t+", ln, maxsplit=1)
                traslado_por = partes[1].strip().upper() if len(partes) > 1 else ""
                idx += 1
            elif up.startswith("REFERENCIA"):
                m_ref = re.search(r"CASO\s+([\w-]+)", ln, flags=re.I)
                if m_ref:
                    caso_ref = m_ref.group(1).strip()
                idx += 1
            elif up.startswith("RAZON REFERENCIA"):
                partes = re.split(r"\t+|\s{2,}", ln, maxsplit=1)
                razon_ref = partes[1].strip() if len(partes) > 1 else ""
                idx += 1
            elif up.startswith("DESCUENTO GLOBAL"):
                m_pct = re.search(r"(\d+(?:\.\d+)?)\s*%", ln)
                if m_pct:
                    descuento_global = float(m_pct.group(1))
                idx += 1
            elif up.startswith("ITEM"):
                encabezados = [h.strip().upper() for h in re.split(r"\t+|\s{2,}", ln) if h.strip()]
                idx += 1
                while idx < len(lineas):
                    fila = lineas[idx]
                    if fila.upper().startswith(("DESCUENTO GLOBAL", "RECARGO GLOBAL", "CASO ")):
                        break
                    valores = [v.strip() for v in re.split(r"\t+|\s{2,}", fila) if v.strip()]
                    if valores:
                        item_dict = {}
                        for pos, col_name in enumerate(encabezados):
                            if pos < len(valores):
                                item_dict[col_name] = valores[pos]
                        items_crudos.append(item_dict)
                    idx += 1
            else:
                idx += 1

        if tipo_glosa not in mapa:
            raise ValueError(f"Tipo de documento '{tipo_glosa}' en CASO {codigo_caso} no reconocido")

        casos.append(
            CasoSetPruebas(
                codigo_caso=codigo_caso,
                tipo_documento_glosa=tipo_glosa,
                tipo_dte=mapa[tipo_glosa],
                motivo_traslado=motivo,
                traslado_por=traslado_por,
                caso_referenciado=caso_ref,
                razon_referencia=razon_ref,
                items_crudos=items_crudos,
                descuento_global_pct=descuento_global,
            )
        )
    return casos


def _clasificar_cod_ref(razon: str) -> int:
    up = (razon or "").strip().upper()
    if up.startswith("ANULA"):
        return 1
    if up.startswith("CORRIGE"):
        return 2
    # MODIFICA / DEVOLUCION
    return 3


def construir_documentos_set_pruebas(
    contenido_txt: str,
    emisor: EmisorDTE,
    folios_iniciales: dict[int, int],
    receptor: Optional[ReceptorDTE] = None,
    fecha_emision: Optional[str] = None,
    transporte_guia: Optional[DatosTransporte] = None,
) -> list[DocumentoDTE]:
    """Construye los objetos `DocumentoDTE` a partir del `.txt` del SII resolviendo referencias y folios correlativos."""
    casos = parsear_set_pruebas_txt(contenido_txt)
    rec = receptor or RECEPTOR_PRUEBA_SII
    f_emis = fecha_emision or date.today().isoformat()
    folios = dict(folios_iniciales)
    por_caso: dict[str, DocumentoDTE] = {}
    resultado: list[DocumentoDTE] = []

    for c in casos:
        td = c.tipo_dte
        folio_actual = int(folios.get(td, 1))
        folios[td] = folio_actual + 1

        refs: list[ReferenciaDTE] = [
            ReferenciaDTE(
                tipo_doc_ref="SET",
                folio_ref=str(folio_actual),
                fecha_ref=f_emis,
                razon_ref=f"CASO {c.codigo_caso}",
            )
        ]

        doc_ref: Optional[DocumentoDTE] = None
        cod_ref: Optional[int] = None
        if c.caso_referenciado:
            if c.caso_referenciado not in por_caso:
                raise ValueError(f"El CASO {c.codigo_caso} referencia al CASO {c.caso_referenciado}, que no existe antes")
            doc_ref = por_caso[c.caso_referenciado]
            cod_ref = _clasificar_cod_ref(c.razon_referencia)
            refs.append(
                ReferenciaDTE(
                    tipo_doc_ref=str(doc_ref.tipo_dte),
                    folio_ref=str(doc_ref.folio),
                    fecha_ref=doc_ref.fecha_emision,
                    cod_ref=cod_ref,
                    razon_ref=c.razon_referencia,
                )
            )

        items_doc: list[ItemDetalle] = []
        descuentos_doc: list[DescuentoRecargoGlobal] = []

        if c.items_crudos:
            for crudo in c.items_crudos:
                nombre = crudo.get("ITEM", "ITEM")
                cant_str = crudo.get("CANTIDAD", "")
                prc_str = crudo.get("PRECIO UNITARIO") or crudo.get("VALOR UNITARIO") or crudo.get("VALOR LINEA") or ""
                unmd = crudo.get("UNIDAD MEDIDA", "")
                desc_str = crudo.get("DESCUENTO ITEM", "").replace("%", "").strip()

                item_base: Optional[ItemDetalle] = None
                if doc_ref is not None:
                    for it_r in doc_ref.items:
                        if it_r.nombre.strip().upper() == nombre.strip().upper():
                            item_base = it_r
                            break

                cantidad = float(cant_str) if cant_str else (item_base.cantidad if item_base and not prc_str else 1.0)
                precio = float(prc_str) if prc_str else (item_base.precio_unitario if item_base else 0.0)
                unidad = unmd or (item_base.unidad if item_base else "")
                desc_pct = float(desc_str) if desc_str else (item_base.descuento_pct if item_base and not prc_str else 0.0)
                es_exento = (
                    td == 34
                    or "EXENTO" in nombre.upper()
                    or (doc_ref is not None and doc_ref.tipo_dte == 34)
                    or (item_base is not None and item_base.exento)
                )

                items_doc.append(
                    ItemDetalle(
                        nombre=nombre,
                        cantidad=cantidad if precio > 0 or cant_str else 0.0,
                        precio_unitario=precio,
                        monto_item=0 if precio == 0 else None,
                        unidad=unidad,
                        exento=es_exento,
                        descuento_pct=desc_pct,
                    )
                )
        elif doc_ref is not None and cod_ref is not None:
            if cod_ref == 1:
                # ANULA: si el documento referenciado era un "CORRIGE GIRO" con monto 0, mantenemos monto 0;
                # si era una factura con montos, copiamos todos sus ítems y descuentos globales.
                tot_ref = doc_ref.calcular_totales()
                if tot_ref["MntTotal"] == 0:
                    items_doc = [
                        ItemDetalle(
                            nombre=doc_ref.items[0].nombre,
                            cantidad=0.0,
                            precio_unitario=0.0,
                            monto_item=0,
                            exento=(doc_ref.tipo_dte == 34),
                        )
                    ]
                else:
                    items_doc = [copy.deepcopy(it) for it in doc_ref.items]
                    descuentos_doc = [copy.deepcopy(dr) for dr in doc_ref.descuentos_recargos]
            elif cod_ref == 2:
                # CORRIGE TEXTO / GIRO: 1 línea sin cantidad ni precio y MontoItem=0 (MntTotal=0)
                texto_corrige = f"DONDE DICE {rec.giro[:25]} DEBE DECIR GIRO CORREGIDO"
                items_doc = [
                    ItemDetalle(
                        nombre=texto_corrige,
                        cantidad=0.0,
                        precio_unitario=0.0,
                        monto_item=0,
                        exento=(doc_ref.tipo_dte == 34),
                    )
                ]

        if c.descuento_global_pct > 0:
            descuentos_doc.append(
                DescuentoRecargoGlobal(
                    tipo_movimiento="D",
                    tipo_valor="%",
                    valor=c.descuento_global_pct,
                    glosa="DESCUENTO GLOBAL ITEMES AFECTOS",
                    exento=(td == 34),
                )
            )

        ind_traslado = None
        tipo_despacho = None
        transporte = None
        if td == 52:
            ind_traslado = MAPA_IND_TRASLADO.get(c.motivo_traslado, 1)
            if c.traslado_por:
                tipo_despacho = MAPA_TIPO_DESPACHO.get(c.traslado_por, 2)
            transporte = transporte_guia

        doc = DocumentoDTE(
            tipo_dte=td,
            folio=folio_actual,
            fecha_emision=f_emis,
            emisor=emisor,
            receptor=rec,
            items=items_doc,
            forma_pago=1 if td in (33, 34) else None,
            tipo_despacho=tipo_despacho,
            ind_traslado=ind_traslado,
            transporte=transporte,
            descuentos_recargos=descuentos_doc,
            referencias=refs,
        )
        por_caso[c.codigo_caso] = doc
        resultado.append(doc)

    return resultado


def construir_envio_set_pruebas(
    contenido_txt: str,
    emisor: EmisorDTE,
    cafs_por_tipo: dict[int, CAFInfo],
    cert: CertFirma,
    rut_envia: str,
    folios_iniciales: Optional[dict[int, int]] = None,
    receptor: Optional[ReceptorDTE] = None,
    fecha_emision: Optional[str] = None,
    fch_resol: Optional[str] = None,
    nro_resol: int = 0,
    transporte_guia: Optional[DatosTransporte] = None,
) -> tuple[list[DocumentoDTE], list[str], str]:
    """Genera todos los DTEs de un Set de Pruebas `.txt`, los timbra, firma y empaqueta en un `<EnvioDTE>` listo para Maullín."""
    folios_init = folios_iniciales or {td: caf.folio_desde for td, caf in cafs_por_tipo.items()}
    docs = construir_documentos_set_pruebas(
        contenido_txt=contenido_txt,
        emisor=emisor,
        folios_iniciales=folios_init,
        receptor=receptor,
        fecha_emision=fecha_emision,
        transporte_guia=transporte_guia,
    )
    dtes_xml: list[str] = []
    for d in docs:
        if d.tipo_dte not in cafs_por_tipo:
            raise ValueError(f"Falta CAF para el TipoDTE {d.tipo_dte} requerido por el Set de Pruebas")
        dte_str = construir_dte(d, cafs_por_tipo[d.tipo_dte], cert=cert)
        dtes_xml.append(dte_str)

    envio_xml = construir_envio_dte(
        dtes_xml=dtes_xml,
        rut_emisor=emisor.rut,
        rut_envia=normalizar_rut(rut_envia),
        rut_receptor="60803000-K",
        fch_resol=fch_resol or (fecha_emision or date.today().isoformat()),
        nro_resol=nro_resol,
        cert=cert,
    )
    return docs, dtes_xml, envio_xml


# --------------------------------------------------------- Etapa 3: Procesador automático de Intercambio Recibido

def procesar_envio_intercambio_recibido(
    envio_dte_recibido_xml: str | bytes,
    rut_receptor_esperado: str,
    rut_firmante: str,
    cert: CertFirma,
    nombre_archivo: str = "ENVIO_DTE_SII.xml",
    recinto_recepcion: str = "Casa Matriz",
    nombre_contacto: str = "Usuario Demo",
    mail_contacto: str = "contacto@jbvmontajes.cl",
) -> dict[str, str]:
    """Lee el `<EnvioDTE>` de prueba entregado por el SII en Etapa 3 (Intercambio) y genera los 3 XML firmados:
    - `RecepcionDTE`: `<RespuestaDTE>` con `<RecepcionEnvio>`
    - `EnvioRecibos`: `<EnvioRecibos>` con `<Recibo>` Ley 19.983
    - `ResultadoDTE`: `<RespuestaDTE>` con `<ResultadoDTE>`
    """
    texto = envio_dte_recibido_xml.decode("iso-8859-1") if isinstance(envio_dte_recibido_xml, bytes) else envio_dte_recibido_xml
    bruto = texto.encode("iso-8859-1")
    raiz = _parse_iso(bruto)
    ns = {"sii": "http://www.sii.cl/SiiDte", "ds": "http://www.w3.org/2000/09/xmldsig#"}

    rut_rec_esp = normalizar_rut(rut_receptor_esperado)
    rut_firma_norm = normalizar_rut(rut_firmante)

    set_el = raiz.find(".//sii:SetDTE", ns)
    if set_el is None:
        raise ValueError("El archivo de intercambio no contiene `<SetDTE>`")
    envio_id = set_el.get("ID") or "SetDoc"
    rut_emisor_env = normalizar_rut(raiz.findtext(".//sii:Caratula/sii:RutEmisor", namespaces=ns) or "")
    rut_receptor_env = normalizar_rut(raiz.findtext(".//sii:Caratula/sii:RutReceptor", namespaces=ns) or "")
    digest_env = (raiz.findtext("./ds:Signature/ds:SignedInfo/ds:Reference/ds:DigestValue", namespaces=ns) or "").strip()

    # Validar el sobre
    ok_schema, _ = validar_contra_xsd(bruto, "EnvioDTE_v10.xsd")
    if not ok_schema:
        estado_env, glosa_env = 1, "Envio Rechazado - Error de Schema"
    elif rut_receptor_env != rut_rec_esp:
        estado_env, glosa_env = 3, "Envio Rechazado - RUT Receptor No Corresponde"
    else:
        estado_env, glosa_env = 0, "Envio Recibido Conforme"

    recepciones_dte: list[DetalleRecepcionDTE] = []
    resultados_dte: list[ResultadoComercialDTE] = []
    recibos_dte: list[ReciboMercaderiaDTE] = []

    dtes = raiz.findall(".//sii:DTE", ns)
    for idx, dte_el in enumerate(dtes, 1):
        td = int(dte_el.findtext(".//sii:IdDoc/sii:TipoDTE", namespaces=ns) or 0)
        folio = int(dte_el.findtext(".//sii:IdDoc/sii:Folio", namespaces=ns) or 0)
        fch_emis = (dte_el.findtext(".//sii:IdDoc/sii:FchEmis", namespaces=ns) or "").strip()
        r_em = normalizar_rut(dte_el.findtext(".//sii:Emisor/sii:RUTEmisor", namespaces=ns) or "")
        r_rc = normalizar_rut(dte_el.findtext(".//sii:Receptor/sii:RUTRecep", namespaces=ns) or "")
        mnt = int(dte_el.findtext(".//sii:Totales/sii:MntTotal", namespaces=ns) or 0)

        if r_em != rut_emisor_env:
            est_doc, glosa_doc = 2, "DTE No Recibido - Error en RUT Emisor"
        elif r_rc != rut_rec_esp:
            est_doc, glosa_doc = 3, "DTE No Recibido - Error en RUT Receptor"
        else:
            est_doc, glosa_doc = 0, "DTE Recibido OK"

        recepciones_dte.append(
            DetalleRecepcionDTE(
                tipo_dte=td,
                folio=folio,
                fecha_emision=fch_emis,
                rut_emisor=r_em,
                rut_receptor=r_rc,
                monto_total=mnt,
                estado_recep_dte=est_doc,
                glosa=glosa_doc,
            )
        )
        est_com = 0 if est_doc == 0 else 2
        glosa_com = "ACEPTADO OK" if est_com == 0 else "RECHAZADO"
        resultados_dte.append(
            ResultadoComercialDTE(
                tipo_dte=td,
                folio=folio,
                fecha_emision=fch_emis,
                rut_emisor=r_em,
                rut_receptor=r_rc,
                monto_total=mnt,
                cod_envio=idx,
                estado_dte=est_com,
                glosa=glosa_com,
            )
        )
        if est_doc == 0 and td in (33, 34, 52):
            recibos_dte.append(
                ReciboMercaderiaDTE(
                    tipo_doc=td,
                    folio=folio,
                    fecha_emision=fch_emis,
                    rut_emisor=r_em,
                    rut_receptor=r_rc,
                    monto_total=mnt,
                    recinto=recinto_recepcion,
                    rut_firma=rut_firma_norm,
                )
            )

    xml_recepcion = construir_respuesta_envio(
        rut_responde=rut_rec_esp,
        rut_recibe=rut_emisor_env,
        id_respuesta=1,
        nombre_contacto=nombre_contacto,
        mail_contacto=mail_contacto,
        recepciones_envio=[
            RecepcionEnvioDTE(
                nombre_archivo=nombre_archivo,
                fecha_recepcion=f"{date.today().isoformat()}T12:00:00",
                cod_envio=1,
                envio_dte_id=envio_id,
                digest=digest_env,
                rut_emisor=rut_emisor_env,
                rut_receptor=rut_receptor_env,
                estado_recep_env=estado_env,
                glosa=glosa_env,
                recepciones_dte=recepciones_dte,
            )
        ],
        cert=cert,
    )
    xml_resultado = construir_respuesta_envio(
        rut_responde=rut_rec_esp,
        rut_recibe=rut_emisor_env,
        id_respuesta=2,
        nombre_contacto=nombre_contacto,
        mail_contacto=mail_contacto,
        resultados_dte=resultados_dte,
        cert=cert,
    )
    xml_recibos = construir_envio_recibos(
        rut_responde=rut_rec_esp,
        rut_recibe=rut_emisor_env,
        nombre_contacto=nombre_contacto,
        mail_contacto=mail_contacto,
        recibos=recibos_dte,
        cert=cert,
    ) if recibos_dte else ""

    return {
        "RecepcionDTE": xml_recepcion,
        "EnvioRecibos": xml_recibos,
        "ResultadoDTE": xml_resultado,
    }


# --------------------------------------------------------- Etapa 2: Generador de Set de Simulación

RECEPTOR_DEMO = ReceptorDTE(
    rut="76.222.222-1",
    razon_social="EMPRESA RECEPTORA DEMO S.A.",
    giro="VENTA E INSTALACION DE BOMBAS",
    direccion="AV. CENTRAL 200",
    comuna="SANTIAGO",
    ciudad="SANTIAGO",
)


def generar_documentos_simulacion(
    emisor: EmisorDTE,
    folios_iniciales: Optional[dict[int, int]] = None,
    receptor: Optional[ReceptorDTE] = None,
    fecha_emision: Optional[str] = None,
    folios: Optional[dict[int, list[int]]] = None,
    receptores: Optional[list[ReceptorDTE]] = None,
) -> list[DocumentoDTE]:
    """Documentos de la Etapa de Simulación en Maullín: operación habitual de JBV, sin referencia SET.

    Por defecto 6 Facturas 33, 3 NC 61 y 1 ND 56 con folios correlativos desde `folios_iniciales`.
    Con `folios` ({tipo: [folios]}) usa exactamente esos números: el SII solo deja timbrar más cuando se gastan
    los disponibles ("Rango máximo autorizado a timbrar" = 1 con 11 folios 33 sin usar, medido 23-11-2026), así que
    la simulación se arma con los huecos que quedaron del Set de Pruebas. Facturas sin tope, 3 NC y 2 ND.
    `receptores` se reparten en rotación entre las facturas; cada NC/ND va al receptor del documento que referencia.
    """
    f_emis = fecha_emision or date.today().isoformat()
    if folios is None:
        ini = folios_iniciales or {}
        folios = {td: [int(ini.get(td, 1)) + i for i in range(n)] for td, n in ((33, 6), (61, 3), (56, 1))}
    recs = receptores or [receptor or RECEPTOR_PRUEBA_SII]

    def it(nombre, cant, unidad, precio, **kw):
        return ItemDetalle(nombre=nombre, cantidad=cant, unidad=unidad, precio_unitario=precio, **kw)

    # Catálogo de facturas en orden de prioridad: las 6 primeras cubren los casos de la versión anterior
    # (simple, 2 ítems, descuento por ítem, descuento global %, descuento global $, mixta afecta+exenta).
    catalogo: list[tuple[list[ItemDetalle], list[DescuentoRecargoGlobal]]] = [
        ([it("Servicio montaje electromecanico pozo profundo", 1, "SERV", 450000)], []),
        ([it("Suscripcion API conectores y facturacion DTE", 1, "MES", 180000),
          it("Soporte ingenieria e integracion", 4, "HORA", 35000)], []),
        ([it("Tablero control y telemetria pozo", 2, "UN", 320000, descuento_pct=10)], []),
        ([it("Mantencion preventiva sala de bombas", 1, "SERV", 500000)],
         [DescuentoRecargoGlobal(tipo_movimiento="D", tipo_valor="%", valor=5, glosa="Descuento convenio")]),
        ([it("Instalacion variador de frecuencia", 1, "SERV", 280000)],
         [DescuentoRecargoGlobal(tipo_movimiento="D", tipo_valor="$", valor=20000, glosa="Atencion comercial")]),
        ([it("Suministro sensores de nivel hidrostatico", 2, "UN", 150000),
          it("Asesoria tecnica exenta en terreno", 1, "SERV", 90000, exento=True)], []),
        ([it("Retiro e instalacion bomba sumergible 6 pulgadas", 1, "SERV", 620000),
          it("Arriendo grua horquilla", 4, "HORA", 45000)], []),
        ([it("Cable sumergible plano 3x10 mm2", 120, "MT", 6900),
          it("Kit empalme termocontraible", 2, "UN", 18500)], []),
        ([it("Instalacion tablero electrico de fuerza", 1, "SERV", 760000)],
         [DescuentoRecargoGlobal(tipo_movimiento="R", tipo_valor="%", valor=8, glosa="Recargo trabajo nocturno")]),
        ([it("Desarrollo software monitoreo remoto bombas", 1, "SERV", 950000)], []),
        ([it("Prueba de bombeo caudal variable", 8, "HORA", 55000),
          it("Informe tecnico de prueba de bombeo", 1, "UN", 120000)], []),
    ]
    f33, f61, f56 = list(folios.get(33, [])), list(folios.get(61, [])), list(folios.get(56, []))
    if len(f33) < 3 and (f61 or f56):
        raise ValueError("La simulación necesita al menos 3 facturas para que las NC/ND tengan a quién referenciar")

    facturas: list[DocumentoDTE] = []
    # El SII exige 20 a 100 documentos en el mismo envío de Simulación (pe_avance2, 23-11-2026): pasado el
    # catálogo se repite con más cantidad por ítem (dataclasses.replace recalcula el descuento por línea).
    for i, folio in enumerate(f33):
        items, globales = catalogo[i % len(catalogo)]
        vuelta = i // len(catalogo)
        items = [replace(x, cantidad=x.cantidad + vuelta, descuento_monto=0, monto_item=None) if x.cantidad else copy.deepcopy(x)
                 for x in items]
        facturas.append(DocumentoDTE(
            tipo_dte=33, folio=folio, fecha_emision=f_emis, emisor=emisor, receptor=recs[i % len(recs)],
            items=items, descuentos_recargos=copy.deepcopy(globales),
        ))

    notas_credito: list[DocumentoDTE] = []
    if len(f61) >= 1:
        d1 = facturas[0]
        notas_credito.append(DocumentoDTE(
            tipo_dte=61, folio=f61[0], fecha_emision=f_emis, emisor=emisor, receptor=d1.receptor,
            items=[it(f"DONDE DICE {d1.receptor.direccion} DEBE DECIR {d1.receptor.direccion} OF 2", 0, "", 0, monto_item=0)],
            referencias=[ReferenciaDTE(tipo_doc_ref="33", folio_ref=str(d1.folio), fecha_ref=f_emis, cod_ref=2,
                                       razon_ref="Corrige direccion del receptor")],
        ))
    if len(f61) >= 2:
        d3 = facturas[2]
        notas_credito.append(DocumentoDTE(
            tipo_dte=61, folio=f61[1], fecha_emision=f_emis, emisor=emisor, receptor=d3.receptor,
            items=[it("Tablero control y telemetria pozo", 1, "UN", 320000, descuento_pct=10)],
            referencias=[ReferenciaDTE(tipo_doc_ref="33", folio_ref=str(d3.folio), fecha_ref=f_emis, cod_ref=3,
                                       razon_ref="Devolucion parcial 1 unidad")],
        ))
    if len(f61) >= 3:
        d2 = facturas[1]
        notas_credito.append(DocumentoDTE(
            tipo_dte=61, folio=f61[2], fecha_emision=f_emis, emisor=emisor, receptor=d2.receptor,
            items=copy.deepcopy(d2.items),
            referencias=[ReferenciaDTE(tipo_doc_ref="33", folio_ref=str(d2.folio), fecha_ref=f_emis, cod_ref=1,
                                       razon_ref="Anula factura")],
        ))

    notas_debito: list[DocumentoDTE] = []
    if len(f56) >= 1 and len(notas_credito) >= 2:
        nc2 = notas_credito[1]
        notas_debito.append(DocumentoDTE(
            tipo_dte=56, folio=f56[0], fecha_emision=f_emis, emisor=emisor, receptor=nc2.receptor,
            items=copy.deepcopy(nc2.items),
            referencias=[ReferenciaDTE(tipo_doc_ref="61", folio_ref=str(nc2.folio), fecha_ref=f_emis, cod_ref=1,
                                       razon_ref="Anula nota de credito electronica")],
        ))
    if len(f56) >= 2 and len(facturas) >= 7:
        d7 = facturas[6]
        notas_debito.append(DocumentoDTE(
            tipo_dte=56, folio=f56[1], fecha_emision=f_emis, emisor=emisor, receptor=d7.receptor,
            items=[it("Arriendo grua horquilla hora adicional", 1, "HORA", 45000)],
            referencias=[ReferenciaDTE(tipo_doc_ref="33", folio_ref=str(d7.folio), fecha_ref=f_emis, cod_ref=3,
                                       razon_ref="Cobro hora adicional de grua")],
        ))

    return facturas + notas_credito + notas_debito

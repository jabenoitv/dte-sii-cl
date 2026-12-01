"""CLI unificado de Certificación SII DTE en Maullín (`python -m dte_sii.cli_certificar`).

Permite a JBV Montajes SpA (76.111.111-6) o a cualquier empresa llegar y certificarse ante el SII en 1 comando por etapa,
una vez descargados el Certificado Digital `.pfx`, los folios CAF de prueba y el archivo `.txt` del Set de Pruebas desde
el Menú de Certificación en Maullín (`https://www.sii.cl/servicios_online/1039-menu_certificacion-1184.html`):
- Inscripción en ambiente de certificación: `https://maullin.sii.cl/cvc_cgi/dte/pe_ingrut`
- Generación de set de pruebas (`.txt`): `https://maullin.sii.cl/cvc_cgi/dte/pe_generar`
- Solicitud de timbraje electrónico (CAF `.xml` de prueba): `https://maullin.sii.cl/cvc_cgi/dte/of_solicita_folios`
- Declarar avance / ver estado: `https://maullin.sii.cl/cvc_cgi/dte/pe_avance1` y `https://maullin.sii.cl/cvc_cgi/dte/pe_avance5`

Subcomandos:
1. `verificar` -> valida el certificado `.pfx` (o autofirmado de prueba), pide semilla en vivo a `maullin.sii.cl`,
   firma `<getToken>` y verifica contra la API STC del SII (`www2.sii.cl/app/stc/recurso/v1/consulta/getConsultaData/`)
   la situación tributaria vigente del RUT emisor.
2. `set-pruebas` -> lee el `.txt` del Set de Pruebas del SII (Básico, Exento o Guía 52), carga los CAF `.xml` de la
   carpeta indicada (o genera CAF de prueba en modo `--autofirmado`), construye todos los `<DTE>` timbrados y el
   `<EnvioDTE>` firmado en `ISO-8859-1`, valida contra `EnvioDTE_v10.xsd`, renderiza los PDFs con código PDF417 real y,
   si se pasa `--subir`, lo envía a `maullin.sii.cl` e imprime el `TrackID`.
3. `simulacion` -> genera entre 10 y 20 documentos DTE (33, 61, 56) para la Etapa 2 de Simulación, valida contra
   `EnvioDTE_v10.xsd`, guarda el XML y los PDFs y opcionalmente lo sube a `maullin.sii.cl`.
4. `intercambio` -> procesa el `<EnvioDTE>` XML descargado en la Etapa 3 de Intercambio desde el SII y genera los 3 XMLs
   firmados exigidos (`RecepcionDTE.xml`, `EnvioRecibos.xml`, `ResultadoDTE.xml`), validados contra
   `RespuestaEnvioDTE_v10.xsd` y `EnvioRecibos_v10.xsd`.
5. `estado` -> consulta el estado de un `TrackID` en `maullin.sii.cl` (`QueryEstUp.jws`).
"""
from __future__ import annotations

import argparse
from datetime import date
import json
import os
from pathlib import Path
import sys
import urllib.request

from . import (
    CAFInfo,
    CertFirma,
    ChoferTransporte,
    ClienteSII,
    DatosTransporte,
    EmisorDTE,
    construir_dte,
    construir_envio_dte,
    construir_envio_set_pruebas,
    construir_get_token_firmado,
    generar_documentos_simulacion,
    normalizar_rut,
    parsear_caf_xml,
    procesar_envio_intercambio_recibido,
    renderizar_pdf_dte,
    validar_contra_xsd,
    verificar_firma_xmldsig,
    verificar_ted_xml,
)
from .caf import generar_caf_prueba
from .certificacion import RECEPTOR_DEMO, RECEPTOR_PRUEBA_SII


def _emisor_desde_args(args) -> EmisorDTE:
    actecos = [int(x.strip()) for x in str(args.actecos).split(",") if x.strip().isdigit()] or [620100]
    return EmisorDTE(
        rut=args.rut_emisor,
        razon_social=args.razon_social,
        giro=args.giro,
        actecos=actecos,
        direccion_origen=args.direccion,
        comuna_origen=args.comuna,
        ciudad_origen=args.ciudad or args.comuna,
    )


def _cargar_cert(args) -> CertFirma:
    if getattr(args, "pfx", None):
        p = Path(args.pfx)
        if not p.is_file():
            raise FileNotFoundError(f"No existe el archivo de certificado PFX/P12: {p}")
        clave = args.pfx_pass if getattr(args, "pfx_pass", None) is not None else os.environ.get("SII_PFX_PASSWORD", "")
        return CertFirma.desde_pfx(p.read_bytes(), clave)
    if getattr(args, "autofirmado", False):
        return CertFirma.generar_autofirmado_prueba(rut_firmante=normalizar_rut(args.rut_envia))
    raise ValueError("Debes indicar `--pfx <ruta.pfx>` (o `--autofirmado` para simulaciones sin certificado real).")


def _cargar_cafs(args, rut_emisor: str) -> dict[int, CAFInfo]:
    cafs: dict[int, CAFInfo] = {}
    if getattr(args, "caf_dir", None):
        d = Path(args.caf_dir)
        if not d.is_dir():
            raise FileNotFoundError(f"No existe la carpeta de folios CAF: {d}")
        for xml_file in sorted(d.glob("*.xml")):
            info = parsear_caf_xml(xml_file.read_bytes())
            cafs[info.tipo_dte] = info
    if not cafs and getattr(args, "autofirmado", False):
        for td in (33, 34, 52, 56, 61):
            _, info = generar_caf_prueba(rut_emisor=rut_emisor, tipo_dte=td, folio_desde=1, folio_hasta=200)
            cafs[td] = info
    if not cafs:
        raise ValueError("No se encontraron archivos CAF `.xml` en `--caf-dir` (usa `--autofirmado` para generar CAF de prueba).")
    return cafs


def _consultar_stc_sii(rut: str) -> dict:
    r_norm = normalizar_rut(rut)
    cuerpo, dv = r_norm.split("-")
    url = "https://www2.sii.cl/app/stc/recurso/v1/consulta/getConsultaData/"
    payload = json.dumps({"rut": cuerpo, "dv": dv, "reAction": "consultaSTC", "reToken": " "}).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        method="POST",
        headers={"Content-Type": "application/json", "User-Agent": "Mozilla/5.0 JBV-DTE/1.0"},
    )
    with urllib.request.urlopen(req, timeout=12) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def cmd_verificar(args) -> int:
    emisor = _emisor_desde_args(args)
    cert = _cargar_cert(args)
    cli = ClienteSII(ambiente="certificacion", cert=cert, min_intervalo_seg=0)
    semilla = cli.obtener_semilla()
    xml_token = construir_get_token_firmado(semilla, cert)
    ok_sig = "<SignatureValue>" in xml_token and "<X509Certificate>" in xml_token

    stc = {}
    try:
        stc = _consultar_stc_sii(emisor.rut)
    except Exception as e:  # noqa: BLE001
        stc = {"error_stc": str(e)}

    token_maullin = None
    err_token = None
    if getattr(args, "pfx", None) and not getattr(args, "sin_token", False):
        try:
            token_maullin = cli.obtener_token()
        except Exception as e:  # noqa: BLE001
            err_token = str(e)

    resumen = {
        "ok": True,
        "ambiente": cli.ambiente,
        "servidor_sii": cli.servidor,
        "emisor_rut": emisor.rut,
        "emisor_razon_social": emisor.razon_social,
        "rut_envia": normalizar_rut(args.rut_envia),
        "semilla_maullin_en_vivo": semilla,
        "get_token_firmado_ok": ok_sig,
        "token_maullin": token_maullin,
        "aviso_token": err_token,
        "situacion_tributaria_sii": {
            "nombre": stc.get("nombre"),
            "inicio_actividades": stc.get("inicioActividades"),
            "fecha_inicio_actividades": stc.get("fechaInicioActividades"),
            "giros": stc.get("girosNegocio") or [],
            "timbrajes": stc.get("timbrajes") or [],
        },
    }
    print(json.dumps(resumen, indent=2, ensure_ascii=False))
    return 0


def _leer_set_txt(ruta: Path) -> str:
    """El .txt que baja Maullín viene en ISO-8859-1; una copia convertida puede venir en UTF-8. Se prueba UTF-8 ESTRICTO
    y si falla se lee como latin-1. Antes se leía con utf-8 + errors="replace": 'Cajón' y 'Pañuelo' quedaban como
    'Caj?n' / 'Pa?uelo' y el SII rechazó el Set Básico 5199165 (SRH, 23-11-2026: "El Item de la Linea 1 No Corresponde
    a lo Especificado" en los casos 1 y 2, y "valores no cuadran" en la NC del caso 6 porque no encontró el ítem)."""
    bruto = ruta.read_bytes()
    try:
        texto = bruto.decode("utf-8")
    except UnicodeDecodeError:
        texto = bruto.decode("latin-1")
    if "\ufffd" in texto:
        raise ValueError(f"El Set de Pruebas {ruta} trae caracteres ilegibles (\\ufffd): no se genera nada.")
    return texto


def _parse_folios(valor: str | None) -> dict[int, int] | None:
    """'33=10,61=6,56=4' -> {33: 10, 61: 6, 56: 4}. Para reenviar un set sin reusar folios ya aceptados por el SII."""
    if not valor:
        return None
    return {int(k): int(v) for k, v in (p.split("=") for p in valor.split(","))}


def _parse_folios_lista(valor: str | None) -> dict[int, list[int]] | None:
    """'33=5-9,14-18,20;61=4,5;56=2' -> {33: [5..9, 14..18, 20], 61: [4, 5], 56: [2]}. Para usar folios sueltos."""
    if not valor:
        return None
    out: dict[int, list[int]] = {}
    for bloque in valor.split(";"):
        td, rangos = bloque.split("=")
        nums: list[int] = []
        for r in rangos.split(","):
            a_, _, b_ = r.partition("-")
            nums += list(range(int(a_), int(b_ or a_) + 1))
        out[int(td)] = nums
    return out


def cmd_set_pruebas(args) -> int:
    emisor = _emisor_desde_args(args)
    cert = _cargar_cert(args)
    cafs = _cargar_cafs(args, emisor.rut)
    txt_path = Path(args.set_txt)
    if not txt_path.is_file():
        raise FileNotFoundError(f"No existe el archivo de Set de Pruebas: {txt_path}")
    contenido_txt = _leer_set_txt(txt_path)

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    transporte_52 = DatosTransporte(
        patente=args.patente or "ABCD12",
        patente_carro=args.patente_carro or "",
        rut_transportista=emisor.rut,
        chofer=ChoferTransporte(rut_chofer=normalizar_rut(args.rut_envia), nombre_chofer=args.nombre_chofer or "CHOFER PRUEBA SII"),
        direccion_destino="TEATINOS 120",
        comuna_destino="SANTIAGO",
        ciudad_destino="SANTIAGO",
        fecha_salida=args.fecha,
        hora_salida="09:00:00",
        fecha_llegada=args.fecha,
    )

    docs, dtes_xml, envio_xml = construir_envio_set_pruebas(
        contenido_txt=contenido_txt,
        emisor=emisor,
        cafs_por_tipo=cafs,
        cert=cert,
        rut_envia=args.rut_envia,
        fch_resol=args.fch_resol,
        nro_resol=args.nro_resol,
        fecha_emision=args.fecha,
        transporte_guia=transporte_52,
        folios_iniciales=_parse_folios(getattr(args, "folios", None)),
    )
    ok_xsd, errores_xsd = validar_contra_xsd(envio_xml, "EnvioDTE_v10.xsd")
    if not ok_xsd:
        raise RuntimeError(f"El EnvioDTE del Set de Pruebas no pasa XSD: {errores_xsd}")
    if not verificar_firma_xmldsig(envio_xml, "SetDTE"):
        raise RuntimeError("La firma XMLDSig de SetDTE no verificó")

    ruta_envio = out_dir / "EnvioDTE_SetPruebas.xml"
    ruta_envio.write_bytes(envio_xml.encode("iso-8859-1"))

    pdfs_generados = []
    if renderizar_pdf_dte is not None and not getattr(args, "sin_pdf", False):
        for doc, dte_x in zip(docs, dtes_xml):
            if not (verificar_ted_xml(dte_x) and verificar_firma_xmldsig(dte_x, "Documento")):
                raise RuntimeError(f"Firma TED/Documento inválida en DTE {doc.tipo_dte} folio {doc.folio}")
            pdf_bytes = renderizar_pdf_dte(doc, dte_x, incluir_cedible=(doc.tipo_dte in (33, 34, 52)), nro_resol=args.nro_resol)
            ruta_pdf = out_dir / f"DTE_{doc.tipo_dte}_Folio_{doc.folio}.pdf"
            ruta_pdf.write_bytes(pdf_bytes)
            pdfs_generados.append(str(ruta_pdf))

    track_id = None
    if getattr(args, "subir", False):
        cli = ClienteSII(ambiente="certificacion", cert=cert)
        resp_up = cli.enviar_envio_dte(args.rut_envia, emisor.rut, envio_xml.encode("iso-8859-1"), token=cli.obtener_token())
        if not resp_up.ok:
            raise RuntimeError(f"Maullín rechazó el envío: STATUS={resp_up.status} ({resp_up.glosa})")
        track_id = resp_up.track_id

    resumen = {
        "ok": True,
        "etapa": "1_set_pruebas",
        "documentos_generados": len(docs),
        "detalle_documentos": [
            {"tipo_dte": d.tipo_dte, "folio": d.folio, "mnt_total": d.calcular_totales()["MntTotal"]}
            for d in docs
        ],
        "xsd_valido": True,
        "firma_xmldsig_valida": True,
        "archivo_envio_xml": str(ruta_envio),
        "pdfs_generados": pdfs_generados,
        "track_id_maullin": track_id,
    }
    print(json.dumps(resumen, indent=2, ensure_ascii=False))
    return 0


def cmd_simulacion(args) -> int:
    emisor = _emisor_desde_args(args)
    cert = _cargar_cert(args)
    cafs = _cargar_cafs(args, emisor.rut)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    folios_ini = {td: cafs[td].folio_desde for td in (33, 61, 56) if td in cafs}
    folios_lista = _parse_folios_lista(getattr(args, "folios_lista", None))
    for td, nums in (folios_lista or {}).items():
        caf = cafs.get(td)
        fuera = [n for n in nums if not caf or not (caf.folio_desde <= n <= caf.folio_hasta)]
        if fuera:
            raise ValueError(f"Folios {td} fuera del CAF cargado: {fuera}")
    docs = generar_documentos_simulacion(
        emisor=emisor,
        folios_iniciales=folios_ini,
        fecha_emision=args.fecha,
        folios=folios_lista,
        receptores=[RECEPTOR_DEMO, RECEPTOR_PRUEBA_SII] if getattr(args, "receptores_reales", False) else None,
    )
    dtes_xml = [construir_dte(d, cafs[d.tipo_dte], cert=cert) for d in docs]
    envio_xml = construir_envio_dte(
        dtes_xml,
        rut_emisor=emisor.rut,
        rut_envia=args.rut_envia,
        fch_resol=args.fch_resol,
        nro_resol=args.nro_resol,
        cert=cert,
    )
    ok_xsd, errores_xsd = validar_contra_xsd(envio_xml, "EnvioDTE_v10.xsd")
    if not ok_xsd:
        raise RuntimeError(f"El EnvioDTE de Simulación no pasa XSD: {errores_xsd}")

    ruta_envio = out_dir / "EnvioDTE_Simulacion.xml"
    ruta_envio.write_bytes(envio_xml.encode("iso-8859-1"))

    track_id = None
    if getattr(args, "subir", False):
        cli = ClienteSII(ambiente="certificacion", cert=cert)
        resp_up = cli.enviar_envio_dte(args.rut_envia, emisor.rut, envio_xml.encode("iso-8859-1"), token=cli.obtener_token())
        if not resp_up.ok:
            raise RuntimeError(f"Maullín rechazó la simulación: STATUS={resp_up.status} ({resp_up.glosa})")
        track_id = resp_up.track_id

    resumen = {
        "ok": True,
        "etapa": "2_simulacion",
        "documentos_generados": len(docs),
        "xsd_valido": True,
        "archivo_envio_xml": str(ruta_envio),
        "track_id_maullin": track_id,
    }
    print(json.dumps(resumen, indent=2, ensure_ascii=False))
    return 0


def cmd_intercambio(args) -> int:
    emisor = _emisor_desde_args(args)
    cert = _cargar_cert(args)
    in_xml = Path(args.xml_recibido)
    if not in_xml.is_file():
        raise FileNotFoundError(f"No existe el XML de intercambio recibido del SII: {in_xml}")
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    respuestas = procesar_envio_intercambio_recibido(
        envio_dte_recibido_xml=in_xml.read_bytes(),
        rut_receptor_esperado=emisor.rut,
        rut_firmante=args.rut_envia,
        cert=cert,
        nombre_archivo=in_xml.name,
        nombre_contacto=args.nombre_contacto,
        mail_contacto=args.mail_contacto,
        recinto_recepcion=f"Casa Matriz {emisor.comuna_origen}",
    )
    archivos_out = {}
    for nombre, esquema in (
        ("RecepcionDTE", "RespuestaEnvioDTE_v10.xsd"),
        ("ResultadoDTE", "RespuestaEnvioDTE_v10.xsd"),
        ("EnvioRecibos", "EnvioRecibos_v10.xsd"),
    ):
        xml_str = respuestas[nombre]
        ok_x, err_x = validar_contra_xsd(xml_str, esquema)
        if not ok_x:
            raise RuntimeError(f"Error XSD en {nombre}: {err_x}")
        p_out = out_dir / f"{nombre}.xml"
        p_out.write_bytes(xml_str.encode("iso-8859-1"))
        archivos_out[nombre] = str(p_out)

    print(json.dumps({"ok": True, "etapa": "3_intercambio", "xsd_valido": True, "archivos": archivos_out}, indent=2, ensure_ascii=False))
    return 0


def cmd_estado(args) -> int:
    emisor = _emisor_desde_args(args)
    cert = _cargar_cert(args)
    cli = ClienteSII(ambiente="certificacion", cert=cert)
    est = cli.consultar_estado_envio(rut_compania=emisor.rut, track_id=args.track_id)
    print(
        json.dumps(
            {
                "ok": est.ok,
                "track_id": est.track_id,
                "estado": est.estado,
                "glosa": est.glosa,
                "aceptados": est.aceptados,
                "informados": est.informados,
                "rechazados": est.rechazados,
                "reparos": est.reparos,
            },
            indent=2,
            ensure_ascii=False,
        )
    )
    return 0 if est.ok else 1


def cmd_libros(args) -> int:
    """Libros de Ventas (IEV, desde el EnvioDTE aceptado) y Compras (IEC, nómina ficticia del set) del Set de Pruebas."""
    from lxml import etree
    from .libros import construir_libro_cv, detalles_compras_desde_set, detalles_ventas_desde_envio

    cert = _cargar_cert(args)
    emisor = _emisor_desde_args(args)
    rut_emisor = normalizar_rut(emisor.rut)
    rut_envia = normalizar_rut(args.rut_envia)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    periodo = args.fecha[:7]
    tmst = f"{args.fecha}T{__import__('datetime').datetime.now().strftime('%H:%M:%S')}"
    schema = etree.XMLSchema(etree.parse(str(Path(__file__).parent / "schemas" / "LibroCV_v10.xsd")))

    ventas = detalles_ventas_desde_envio(Path(args.envio_xml).read_bytes())
    compras, fct = detalles_compras_desde_set(_leer_set_txt(Path(args.set_txt)), args.fecha)
    libros = {
        "ventas": construir_libro_cv("VENTA", rut_emisor, rut_envia, periodo, args.fch_resol, args.nro_resol,
                                     args.folio_notif_ventas, ventas, tmst, cert=cert,
                                     tipo_libro=args.tipo_libro_ventas),
        "compras": construir_libro_cv("COMPRA", rut_emisor, rut_envia, periodo, args.fch_resol, args.nro_resol,
                                      args.folio_notif_compras, compras, tmst, cert=cert, fct_prop=fct),
    }
    resumen: dict = {"ok": True, "etapa": "1_libros", "periodo": periodo, "libros": {}}
    if getattr(args, "solo", None):
        libros = {args.solo: libros[args.solo]}
    cli = ClienteSII(ambiente="certificacion", cert=cert) if args.subir else None
    token = cli.obtener_token() if cli else None
    for nombre, xml in libros.items():
        datos = xml.encode("iso-8859-1")
        if not schema.validate(etree.fromstring(datos)):
            raise RuntimeError(f"Libro de {nombre} no valida contra LibroCV_v10.xsd: {schema.error_log}")
        if not verificar_firma_xmldsig(xml, "EnvioLibro"):
            raise RuntimeError(f"Firma del libro de {nombre} no verifica localmente")
        ruta = out_dir / f"Libro_{nombre.capitalize()}_{periodo}.xml"
        ruta.write_bytes(datos)
        info = {"archivo": str(ruta), "detalles": len(ventas if nombre == "ventas" else compras)}
        if cli:
            resp = cli.enviar_envio_dte(args.rut_envia, emisor.rut, datos, token=token, nombre_archivo=ruta.name)
            if not resp.ok:
                raise RuntimeError(f"Maullín rechazó el libro de {nombre}: STATUS={resp.status} ({resp.glosa})")
            info["track_id_maullin"] = resp.track_id
        resumen["libros"][nombre] = info
    print(json.dumps(resumen, indent=2, ensure_ascii=False))
    return 0


def construir_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="dte_sii.cli_certificar", description="Automatizador de Certificación SII DTE en Maullín")
    p.add_argument("--rut-emisor", default=os.environ.get("SII_EMISOR_RUT", "76.111.111-6"))
    p.add_argument("--razon-social", default=os.environ.get("SII_EMISOR_RAZON", "EMPRESA DEMO SPA"))
    p.add_argument("--giro", default=os.environ.get("SII_EMISOR_GIRO", "INSTALACION DE MAQUINARIA Y EQUIPOS INDUSTRIALES"))
    p.add_argument("--actecos", default=os.environ.get("SII_EMISOR_ACTECOS", "332000,432100,432900,465909"))
    p.add_argument("--direccion", default=os.environ.get("SII_EMISOR_DIRECCION", "AV. EJEMPLO 100"))
    p.add_argument("--comuna", default=os.environ.get("SII_EMISOR_COMUNA", "RANCAGUA"))
    p.add_argument("--ciudad", default=os.environ.get("SII_EMISOR_CIUDAD", "RANCAGUA"))
    p.add_argument("--rut-envia", default=os.environ.get("SII_RUT_ENVIA", "11.111.111-1"))
    p.add_argument("--fch-resol", default=os.environ.get("SII_FCH_RESOL", date.today().isoformat()))
    p.add_argument("--nro-resol", type=int, default=int(os.environ.get("SII_NRO_RESOL", "0")))
    p.add_argument("--fecha", default=date.today().isoformat())
    p.add_argument("--pfx", default=os.environ.get("SII_PFX_PATH", ""))
    p.add_argument("--pfx-pass", default=None)
    p.add_argument("--autofirmado", action="store_true", help="Usar certificado y CAF de prueba (para ensayo offline)")

    sub = p.add_subparsers(dest="comando", required=True)

    s_ver = sub.add_parser("verificar", help="Verifica certificado, semilla en vivo de Maullín y situación tributaria STC del SII")
    s_ver.add_argument("--sin-token", action="store_true")
    s_ver.set_defaults(fn=cmd_verificar)

    s_set = sub.add_parser("set-pruebas", help="Etapa 1: Procesa el .txt del Set de Pruebas SII y genera EnvioDTE + PDFs")
    s_set.add_argument("--set-txt", required=True, help="Ruta al archivo .txt del Set de Pruebas descargado de Maullín")
    s_set.add_argument("--caf-dir", default="", help="Carpeta con los archivos CAF .xml descargados de Maullín")
    s_set.add_argument("--out-dir", required=True, help="Carpeta de salida para EnvioDTE_SetPruebas.xml y PDFs")
    s_set.add_argument("--patente", default="ABCD12")
    s_set.add_argument("--patente-carro", default="")
    s_set.add_argument("--nombre-chofer", default="CARLOS SOTO")
    s_set.add_argument("--sin-pdf", action="store_true")
    s_set.add_argument("--subir", action="store_true", help="Subir automáticamente el EnvioDTE a maullin.sii.cl")
    s_set.add_argument("--folios", default="", help="Folio inicial por tipo, ej. 33=10,61=6,56=4 (al reenviar, no reusar folios aceptados)")
    s_set.set_defaults(fn=cmd_set_pruebas)

    s_lib = sub.add_parser("libros", help="Etapa 1: Libros de Ventas y Compras del Set de Pruebas (IEV/IEC)")
    s_lib.add_argument("--set-txt", required=True, help="Ruta al .txt del Set de Pruebas (trae el set de Libro de Compras)")
    s_lib.add_argument("--envio-xml", required=True, help="EnvioDTE del Set Básico ya aceptado por el SII")
    s_lib.add_argument("--out-dir", required=True)
    s_lib.add_argument("--folio-notif-ventas", type=int, default=1, help="1 según instructivo SII; usar uno nuevo al re-enviar")
    s_lib.add_argument("--folio-notif-compras", type=int, default=2, help="2 según instructivo SII; usar uno nuevo al re-enviar")
    s_lib.add_argument("--solo", choices=["ventas", "compras"], help="Generar/subir solo ese libro (el otro ya está conforme)")
    s_lib.add_argument("--tipo-libro-ventas", choices=["ESPECIAL", "MENSUAL"], default="ESPECIAL")
    s_lib.add_argument("--subir", action="store_true")
    s_lib.set_defaults(fn=cmd_libros)

    s_sim = sub.add_parser("simulacion", help="Etapa 2: Genera los 10 DTEs de Simulación y su EnvioDTE validado")
    s_sim.add_argument("--caf-dir", default="", help="Carpeta con los archivos CAF .xml")
    s_sim.add_argument("--out-dir", required=True, help="Carpeta de salida para EnvioDTE_Simulacion.xml")
    s_sim.add_argument("--folios-lista", help="Folios exactos: '33=5-9,14-18,20;61=4,5,9;56=2,3'")
    s_sim.add_argument("--receptores-reales", action="store_true", help="Reparte las facturas entre Empresa Receptora Demo y el SII")
    s_sim.add_argument("--subir", action="store_true", help="Subir automáticamente el EnvioDTE a maullin.sii.cl")
    s_sim.set_defaults(fn=cmd_simulacion)

    s_int = sub.add_parser("intercambio", help="Etapa 3: Procesa el XML recibido del SII y genera RecepcionDTE, EnvioRecibos y ResultadoDTE")
    s_int.add_argument("--xml-recibido", required=True, help="Ruta al archivo XML descargado en Etapa de Intercambio")
    s_int.add_argument("--out-dir", required=True, help="Carpeta de salida para los 3 XMLs de respuesta")
    s_int.add_argument("--nombre-contacto", default="Usuario Demo")
    s_int.add_argument("--mail-contacto", default="contacto@ejemplo.cl")
    s_int.set_defaults(fn=cmd_intercambio)

    s_est = sub.add_parser("estado", help="Consulta el estado de un TrackID en Maullín")
    s_est.add_argument("--track-id", required=True)
    s_est.set_defaults(fn=cmd_estado)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = construir_parser()
    args = parser.parse_args(argv)
    return int(args.fn(args))


if __name__ == "__main__":
    sys.exit(main())

"""Motor de Facturación Electrónica SII (DTE v1.0) — JBV Ingeniería y Montajes SpA.

Licencia dual: AGPL-3.0-or-later o Licencia Comercial de JBV Ingeniería y Montajes SpA (ver LICENSE y COMMERCIAL-LICENSE.md).
Cumple con:
- Esquemas oficiales del SII (DTE_v10.xsd, EnvioDTE_v10.xsd, SiiTypes_v10.xsd, xmldsig_v10.xsd).
- Resolución Exenta SII N° 80/2014, N° 99/2014, N° 100/2014, N° 58/2017 (vigencia CAF 6 meses) y N° 144/2026 (Guía 52 con PatenteCarro, FchSalida, HraSalida, FchLlegada).
- Timbre Electrónico DTE (<TED version="1.0">) firmado en RSA-SHA1 sobre <DD> aplanado en ISO-8859-1.
- Firma electrónica XMLDSig (C14N http://www.w3.org/TR/2001/REC-xml-c14n-20010315 + rsa-sha1) en <DTE> y <EnvioDTE>.
"""
from .modelos import (
    ChoferTransporte,
    DatosTransporte,
    DescuentoRecargoGlobal,
    DocumentoDTE,
    EmisorDTE,
    ItemDetalle,
    ReceptorDTE,
    ReferenciaDTE,
    normalizar_rut,
    validar_rut,
)
from .caf import AlmacenCAF, CAFInfo, ErrorCAF, parsear_caf_xml
from .ted import construir_ted_xml, verificar_ted_xml
from .firma import CertFirma, firmar_dte_xml, firmar_envio_dte_xml, verificar_firma_xmldsig
from .xml_dte import ErrorDTE, construir_dte, construir_envio_dte, validar_contra_xsd
from .boleta import (
    BoletaElectronica,
    ReceptorBoleta,
    ReferenciaBoleta,
    construir_boleta,
    construir_envio_boleta,
    firmar_envio_boleta_xml,
)
from .rvd import (
    FECHA_FIN_OBLIGACION_RVD,
    ResumenConsumo,
    construir_consumo_folios,
    construir_rvd_desde_boletas,
    firmar_consumo_folios_xml,
    resumir_boletas,
    rvd_es_obligatorio,
)
from .pdf_dte import generar_pdf417_png_bytes, renderizar_boleta_pdf, renderizar_pdf_dte
from .cliente_boleta import (
    ClienteBoletaREST,
    RespuestaEnvioBoleta,
    construir_request_envio_boleta,
    parsear_respuesta_envio_boleta,
)
from .cliente_sii import (
    ClienteSII,
    ErrorAmbienteSII,
    ErrorClienteSII,
    EstadoDTESII,
    EstadoEnvioSII,
    RespuestaUploadSII,
    construir_get_token_firmado,
    construir_multipart_dte_upload,
)
from .intercambio import (
    DetalleRecepcionDTE,
    RecepcionEnvioDTE,
    ReciboMercaderiaDTE,
    ResultadoComercialDTE,
    construir_envio_recibos,
    construir_respuesta_envio,
)
from .certificacion import (
    CasoSetPruebas,
    construir_documentos_set_pruebas,
    construir_envio_set_pruebas,
    generar_documentos_simulacion,
    parsear_set_pruebas_txt,
    procesar_envio_intercambio_recibido,
)
from .certificacion_boleta import (
    construir_boletas_set_pruebas,
    construir_envio_set_boleta,
    empaquetar_certificacion_boleta,
)

__all__ = [
    "AlmacenCAF",
    "BoletaElectronica",
    "CAFInfo",
    "CasoSetPruebas",
    "CertFirma",
    "ChoferTransporte",
    "ClienteBoletaREST",
    "ClienteSII",
    "DatosTransporte",
    "DescuentoRecargoGlobal",
    "DetalleRecepcionDTE",
    "DocumentoDTE",
    "EmisorDTE",
    "ErrorAmbienteSII",
    "ErrorCAF",
    "ErrorClienteSII",
    "ErrorDTE",
    "EstadoDTESII",
    "EstadoEnvioSII",
    "FECHA_FIN_OBLIGACION_RVD",
    "ItemDetalle",
    "RecepcionEnvioDTE",
    "ResumenConsumo",
    "ReceptorBoleta",
    "ReceptorDTE",
    "ReciboMercaderiaDTE",
    "ReferenciaBoleta",
    "ReferenciaDTE",
    "RespuestaEnvioBoleta",
    "RespuestaUploadSII",
    "ResultadoComercialDTE",
    "construir_boleta",
    "construir_boletas_set_pruebas",
    "construir_consumo_folios",
    "construir_documentos_set_pruebas",
    "construir_dte",
    "construir_envio_boleta",
    "construir_envio_dte",
    "construir_envio_set_boleta",
    "construir_rvd_desde_boletas",
    "construir_envio_recibos",
    "construir_envio_set_pruebas",
    "construir_get_token_firmado",
    "construir_multipart_dte_upload",
    "construir_request_envio_boleta",
    "construir_respuesta_envio",
    "construir_ted_xml",
    "empaquetar_certificacion_boleta",
    "firmar_consumo_folios_xml",
    "firmar_dte_xml",
    "firmar_envio_boleta_xml",
    "firmar_envio_dte_xml",
    "generar_documentos_simulacion",
    "generar_pdf417_png_bytes",
    "normalizar_rut",
    "parsear_caf_xml",
    "parsear_respuesta_envio_boleta",
    "parsear_set_pruebas_txt",
    "procesar_envio_intercambio_recibido",
    "renderizar_boleta_pdf",
    "resumir_boletas",
    "rvd_es_obligatorio",
    "renderizar_pdf_dte",
    "validar_contra_xsd",
    "validar_rut",
    "verificar_firma_xmldsig",
    "verificar_ted_xml",
]

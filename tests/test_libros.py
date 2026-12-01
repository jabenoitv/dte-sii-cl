"""Libros de certificación (IEV/IEC): parseo del set de compras y cuadre de montos, sin red."""
from pathlib import Path

import pytest

from dte_sii.libros import construir_libro_cv, detalles_compras_desde_set, _dv

SET_COMPRAS = """SET LIBRO DE COMPRAS - NUMERO DE ATENCION: 5199169
 
==========================================================================
TIPO DOCUMENTO\t\t\t\tFOLIO
OBSERVACIONES
MONTO EXENTO\tMONTO AFECTO
==========================================================================
FACTURA\t\t\t\t\t234
FACTURA DEL GIRO CON DERECHO A CREDITO
\t\t   5148

FACTURA ELECTRONICA \t\t\t 32
FACTURA DEL GIRO CON DERECHO A CREDITO
   7940\t\t   4028

FACTURA\t\t\t\t\t781
FACTURA CON IVA USO COMUN
\t\t  29591

FACTURA ELECTRONICA\t\t\t 67
ENTREGA GRATUITA DEL PROVEEDOR
\t\t   8960

FACTURA DE COMPRA ELECTRONICA\t\t  9
COMPRA CON RETENCION TOTAL DEL IVA
\t\t   9040
==========================================================================

OBSERVACIONES GENERALES
-----------------------
EN FACTURA CON IVA USO COMUN CONSIDERE QUE EL FACTOR DE PROPORCIONALIDAD 
DEL IVA ES DE 0.60
"""


def test_compras_se_leen_con_sus_reglas():
    dets, fct = detalles_compras_desde_set(SET_COMPRAS, "2026-11-23")
    assert fct == 0.6
    por_folio = {d.folio: d for d in dets}
    assert [d.tipo_doc for d in dets] == [30, 33, 30, 33, 46]
    assert (por_folio[32].monto_exento, por_folio[32].monto_neto, por_folio[32].monto_total) == (7940, 4028, 12733)
    assert por_folio[781].iva_uso_comun == 5622 and por_folio[781].monto_iva == 0
    assert por_folio[67].iva_no_rec == [(4, 1702)] and por_folio[67].monto_iva == 0
    # Retención total en COMPRAS: OtrosImp 15 y MntTotal = neto (rechazos reales del SII documentados).
    assert por_folio[9].otros_imp == [(15, 19, 1718)] and por_folio[9].monto_total == 9040
    assert por_folio[9].factura_compra


def test_libro_compras_resumen_uso_comun():
    dets, fct = detalles_compras_desde_set(SET_COMPRAS, "2026-11-23")
    xml = construir_libro_cv("COMPRA", "76111111-6", "11111111-1", "2026-11", "2026-11-23", 0, 2, dets,
                             "2026-11-23T12:00:00", fct_prop=fct)
    assert "<FctProp>0.6</FctProp>" in xml and "<TotCredIVAUsoComun>3373</TotCredIVAUsoComun>" in xml
    assert "<FolioNotificacion>2</FolioNotificacion>" in xml and "<TipoLibro>ESPECIAL</TipoLibro>" in xml


def test_libro_vacio_no_se_construye():
    with pytest.raises(ValueError):
        construir_libro_cv("VENTA", "76111111-6", "11111111-1", "2026-11", "2026-11-23", 0, 1, [], "2026-11-23T12:00:00")


def test_dv_rut():
    assert _dv(76111111) == "6" and _dv(11111111) == "1" and _dv(60803000) == "K"

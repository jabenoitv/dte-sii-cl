"""Modelos de datos y validaciones aritméticas/tributarias para DTE SII (tipos 33, 34, 52, 56, 61)."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from typing import Optional

TIPOS_DTE_VALIDOS = {
    33: "FACTURA ELECTRÓNICA",
    34: "FACTURA NO AFECTA O EXENTA ELECTRÓNICA",
    52: "GUÍA DE DESPACHO ELECTRÓNICA",
    56: "NOTA DE DÉBITO ELECTRÓNICA",
    61: "NOTA DE CRÉDITO ELECTRÓNICA",
}

TASA_IVA_POR_DEFECTO = 19.0


class ErrorValidacionDTE(ValueError):
    pass


def calcular_dv_rut(cuerpo: int | str) -> str:
    s = re.sub(r"\D", "", str(cuerpo))
    if not s:
        raise ErrorValidacionDTE("RUT vacío")
    acum = 0
    mult = 2
    for ch in reversed(s):
        acum += int(ch) * mult
        mult = 2 if mult == 7 else mult + 1
    resto = 11 - (acum % 11)
    if resto == 11:
        return "0"
    if resto == 10:
        return "K"
    return str(resto)


def normalizar_rut(rut: str) -> str:
    limpio = re.sub(r"[^0-9kK]", "", (rut or "").strip()).upper()
    if len(limpio) < 2:
        raise ErrorValidacionDTE(f"RUT inválido: '{rut}'")
    cuerpo, dv = limpio[:-1], limpio[-1]
    cuerpo_int = int(cuerpo)
    esperado = calcular_dv_rut(cuerpo_int)
    if dv != esperado:
        raise ErrorValidacionDTE(f"RUT '{rut}' tiene dígito verificador inválido (esperado -{esperado})")
    return f"{cuerpo_int}-{dv}"


def validar_rut(rut: str) -> bool:
    try:
        normalizar_rut(rut)
        return True
    except ErrorValidacionDTE:
        return False


def limpiar_iso8859_1(texto: str, max_len: Optional[int] = None) -> str:
    """Garantiza que el string sea codificable en ISO-8859-1 y recorta al largo máximo del XSD SII."""
    s = (texto or "").strip()
    s = s.encode("iso-8859-1", errors="replace").decode("iso-8859-1")
    if max_len is not None:
        s = s[:max_len]
    return s


@dataclass
class EmisorDTE:
    rut: str
    razon_social: str
    giro: str
    actecos: list[int]
    direccion_origen: str
    comuna_origen: str
    ciudad_origen: str = ""
    telefono: str = ""
    correo: str = ""
    cdg_sii_sucur: str = ""

    def __post_init__(self):
        self.rut = normalizar_rut(self.rut)
        self.razon_social = limpiar_iso8859_1(self.razon_social, 100)
        self.giro = limpiar_iso8859_1(self.giro, 80)
        self.direccion_origen = limpiar_iso8859_1(self.direccion_origen, 70)
        self.comuna_origen = limpiar_iso8859_1(self.comuna_origen, 20)
        self.ciudad_origen = limpiar_iso8859_1(self.ciudad_origen or self.comuna_origen, 20)
        if not self.actecos or not (1 <= len(self.actecos) <= 4):
            raise ErrorValidacionDTE("El Emisor debe informar entre 1 y 4 códigos ACTECO")
        for ac in self.actecos:
            if not (10000 <= int(ac) <= 999999):
                raise ErrorValidacionDTE(f"Código ACTECO inválido: {ac}")


@dataclass
class ReceptorDTE:
    rut: str
    razon_social: str
    giro: str
    direccion: str
    comuna: str
    ciudad: str = ""
    contacto: str = ""
    correo: str = ""

    def __post_init__(self):
        self.rut = normalizar_rut(self.rut)
        self.razon_social = limpiar_iso8859_1(self.razon_social, 100)
        self.giro = limpiar_iso8859_1(self.giro, 40)
        self.direccion = limpiar_iso8859_1(self.direccion, 70)
        self.comuna = limpiar_iso8859_1(self.comuna, 20)
        self.ciudad = limpiar_iso8859_1(self.ciudad or self.comuna, 20)


@dataclass
class ChoferTransporte:
    rut_chofer: str
    nombre_chofer: str

    def __post_init__(self):
        self.rut_chofer = normalizar_rut(self.rut_chofer)
        self.nombre_chofer = limpiar_iso8859_1(self.nombre_chofer, 30)


@dataclass
class DatosTransporte:
    """Bloque <Transporte> según DTE_v10.xsd (incluye campos Res. Ex. SII N° 144/2026)."""
    patente: str = ""
    patente_carro: str = ""
    rut_transportista: str = ""
    chofer: Optional[ChoferTransporte] = None
    direccion_destino: str = ""
    comuna_destino: str = ""
    ciudad_destino: str = ""
    fecha_salida: str = ""   # YYYY-MM-DD
    hora_salida: str = ""    # HH:MM:SS
    fecha_llegada: str = ""  # YYYY-MM-DD

    def __post_init__(self):
        self.patente = limpiar_iso8859_1(self.patente, 8).upper()
        self.patente_carro = limpiar_iso8859_1(self.patente_carro, 8).upper()
        if self.rut_transportista:
            self.rut_transportista = normalizar_rut(self.rut_transportista)
        self.direccion_destino = limpiar_iso8859_1(self.direccion_destino, 70)
        self.comuna_destino = limpiar_iso8859_1(self.comuna_destino, 20)
        self.ciudad_destino = limpiar_iso8859_1(self.ciudad_destino, 20)
        for campo_fecha in (self.fecha_salida, self.fecha_llegada):
            if campo_fecha:
                date.fromisoformat(campo_fecha)
        if self.hora_salida and not re.fullmatch(r"\d{2}:\d{2}:\d{2}", self.hora_salida):
            raise ErrorValidacionDTE(f"Hora de salida inválida '{self.hora_salida}' (use HH:MM:SS)")


@dataclass
class ItemDetalle:
    nombre: str
    cantidad: float = 1.0
    precio_unitario: float = 0.0
    monto_item: Optional[int] = None
    unidad: str = ""
    descripcion: str = ""
    codigo_tipo: str = ""
    codigo_valor: str = ""
    exento: bool = False
    descuento_pct: float = 0.0
    descuento_monto: int = 0

    def __post_init__(self):
        self.nombre = limpiar_iso8859_1(self.nombre, 80)
        if not self.nombre:
            raise ErrorValidacionDTE("Todo ítem de detalle debe tener nombre (NmbItem)")
        self.descripcion = limpiar_iso8859_1(self.descripcion, 1000)
        self.unidad = limpiar_iso8859_1(self.unidad, 4)
        self.codigo_tipo = limpiar_iso8859_1(self.codigo_tipo, 10)
        self.codigo_valor = limpiar_iso8859_1(self.codigo_valor, 35)
        if self.cantidad < 0 or self.precio_unitario < 0:
            raise ErrorValidacionDTE(f"Cantidad o precio negativo en ítem '{self.nombre}'")
        bruto = round(self.cantidad * self.precio_unitario)
        if self.descuento_pct > 0 and self.descuento_monto == 0:
            self.descuento_monto = int(round(bruto * (self.descuento_pct / 100.0)))
        calculado = int(round(bruto - self.descuento_monto))
        if self.monto_item is None:
            self.monto_item = calculado
        else:
            self.monto_item = int(self.monto_item)
            # Regla de cuadratura aritmética: cuando hay cantidad y precio > 0, exigir cuadratura exacta (±1 peso por redondeo)
            if self.cantidad > 0 and self.precio_unitario > 0 and abs(self.monto_item - calculado) > 1:
                raise ErrorValidacionDTE(
                    f"Descuadre aritmético en ítem '{self.nombre}': "
                    f"cantidad ({self.cantidad}) x precio ({self.precio_unitario}) - desc ({self.descuento_monto}) = {calculado}, "
                    f"pero se informó MontoItem={self.monto_item}"
                )


@dataclass
class DescuentoRecargoGlobal:
    tipo_movimiento: str  # 'D' (descuento) o 'R' (recargo)
    tipo_valor: str       # '%' o '$'
    valor: float
    glosa: str = ""
    exento: bool = False

    def __post_init__(self):
        self.tipo_movimiento = self.tipo_movimiento.strip().upper()
        if self.tipo_movimiento not in ("D", "R"):
            raise ErrorValidacionDTE("TpoMov en DscRcgGlobal debe ser 'D' o 'R'")
        if self.tipo_valor not in ("%", "$"):
            raise ErrorValidacionDTE("TpoValor en DscRcgGlobal debe ser '%' o '$'")
        self.glosa = limpiar_iso8859_1(self.glosa, 45)


@dataclass
class ReferenciaDTE:
    tipo_doc_ref: str     # ej. '33', '52', '801' (OC), '802' (Nota de pedido), 'SET'
    folio_ref: str
    fecha_ref: str        # YYYY-MM-DD
    cod_ref: Optional[int] = None  # 1: Anula doc, 2: Corrige texto, 3: Corrige montos
    razon_ref: str = ""

    def __post_init__(self):
        self.tipo_doc_ref = limpiar_iso8859_1(str(self.tipo_doc_ref), 3)
        self.folio_ref = limpiar_iso8859_1(str(self.folio_ref), 18)
        date.fromisoformat(self.fecha_ref)
        if self.cod_ref is not None and int(self.cod_ref) not in (1, 2, 3):
            raise ErrorValidacionDTE("CodRef debe ser 1 (Anula), 2 (Corrige texto) o 3 (Corrige montos)")
        self.razon_ref = limpiar_iso8859_1(self.razon_ref, 90)


@dataclass
class DocumentoDTE:
    tipo_dte: int
    folio: int
    fecha_emision: str  # YYYY-MM-DD
    emisor: EmisorDTE
    receptor: ReceptorDTE
    items: list[ItemDetalle]
    forma_pago: Optional[int] = 1        # 1: Contado, 2: Crédito, 3: Sin costo
    tipo_despacho: Optional[int] = None  # 1: Por cuenta receptor, 2: Por cuenta emisor a instal. cliente, 3: A otras instal.
    ind_traslado: Optional[int] = None   # 1..9 obligatorio en Guía 52
    transporte: Optional[DatosTransporte] = None
    descuentos_recargos: list[DescuentoRecargoGlobal] = field(default_factory=list)
    referencias: list[ReferenciaDTE] = field(default_factory=list)
    tasa_iva: float = TASA_IVA_POR_DEFECTO

    def __post_init__(self):
        self.tipo_dte = int(self.tipo_dte)
        if self.tipo_dte not in TIPOS_DTE_VALIDOS:
            raise ErrorValidacionDTE(f"TipoDTE {self.tipo_dte} no soportado (válidos: {sorted(TIPOS_DTE_VALIDOS)})")
        self.folio = int(self.folio)
        if self.folio <= 0:
            raise ErrorValidacionDTE(f"Folio inválido: {self.folio}")
        date.fromisoformat(self.fecha_emision)
        if not self.items or not (1 <= len(self.items) <= 60):
            raise ErrorValidacionDTE("Un DTE debe tener entre 1 y 60 líneas de detalle")
        if self.tipo_dte == 52 and self.ind_traslado is None:
            raise ErrorValidacionDTE("La Guía de Despacho (52) exige IndTraslado (1=Venta, 5=Traslado interno, 6=Otros no venta, etc.)")
        if self.tipo_dte in (56, 61) and not self.referencias:
            raise ErrorValidacionDTE(f"El DTE tipo {self.tipo_dte} exige al menos una Referencia (<Referencia>)")

    def calcular_totales(self) -> dict[str, int | float]:
        """Calcula MntNeto, MntExe, IVA y MntTotal aplicando descuentos/recargos globales según reglas SII."""
        neto = sum(int(it.monto_item or 0) for it in self.items if not it.exento)
        exento = sum(int(it.monto_item or 0) for it in self.items if it.exento)

        for dr in self.descuentos_recargos:
            base = exento if dr.exento else neto
            delta = int(round(base * (dr.valor / 100.0))) if dr.tipo_valor == "%" else int(round(dr.valor))
            if dr.tipo_movimiento == "D":
                if dr.exento:
                    exento = max(0, exento - delta)
                else:
                    neto = max(0, neto - delta)
            else:
                if dr.exento:
                    exento += delta
                else:
                    neto += delta

        if self.tipo_dte == 34:
            exento += neto
            neto = 0
            iva = 0
        elif neto > 0:
            iva = int(round(neto * (self.tasa_iva / 100.0)))
        else:
            iva = 0

        total = neto + exento + iva
        return {
            "MntNeto": neto,
            "MntExe": exento,
            "TasaIVA": self.tasa_iva if neto > 0 else 0,
            "IVA": iva,
            "MntTotal": total,
        }

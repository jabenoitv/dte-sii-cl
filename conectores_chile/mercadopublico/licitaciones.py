"""Conector de Licitaciones y Compras Públicas (Mercado Público Chile / ChileCompra)."""
from __future__ import annotations

import datetime
import os
from typing import Any, Dict, Optional

import httpx


class ConectorMercadoPublico:
    """Cliente para la API pública de Mercado Público de ChileCompra."""

    BASE_URL = "https://api.mercadopublico.cl/servicios/v1/publico"

    def __init__(self, ticket: Optional[str] = None):
        self.ticket = (ticket or os.environ.get("MERCADOPUBLICO_TICKET", "")).strip()
        if not self.ticket:
            raise ValueError(
                "Debes indicar `ticket` o definir la variable de entorno MERCADOPUBLICO_TICKET "
                "(solicítalo en https://api.mercadopublico.cl/)."
            )

    def buscar_licitaciones_dia(
        self,
        fecha_ddmmyyyy: Optional[str] = None,
        termino_filtro: Optional[str] = None,
        limite: int = 50,
    ) -> Dict[str, Any]:
        """Obtiene las licitaciones publicadas en una fecha dada (por defecto hoy)."""
        if not fecha_ddmmyyyy:
            hoy = datetime.date.today()
            fecha_ddmmyyyy = f"{hoy.day:02d}{hoy.month:02d}{hoy.year:04d}"

        url = f"{self.BASE_URL}/licitaciones.json"
        params = {"fecha": fecha_ddmmyyyy, "ticket": self.ticket}

        with httpx.Client(timeout=15.0) as client:
            resp = client.get(url, params=params)
            if resp.status_code != 200:
                raise RuntimeError(f"Error {resp.status_code} desde Mercado Público: {resp.text[:200]}")
            data = resp.json()

        total = data.get("Cantidad", 0)
        listado = data.get("Listado", [])

        if termino_filtro:
            termino = termino_filtro.lower()
            listado = [
                lic
                for lic in listado
                if termino in (lic.get("Nombre") or "").lower()
                or termino in (lic.get("CodigoExterno") or "").lower()
            ]

        listado_filtrado = listado[:limite]

        return {
            "fecha": fecha_ddmmyyyy,
            "total_publicadas_dia": total,
            "cantidad_resultado": len(listado_filtrado),
            "filtro_aplicado": termino_filtro,
            "licitaciones": [
                {
                    "codigo_externo": lic.get("CodigoExterno"),
                    "nombre": lic.get("Nombre"),
                    "codigo_estado": lic.get("CodigoEstado"),
                    "fecha_cierre": lic.get("FechaCierre"),
                }
                for lic in listado_filtrado
            ],
        }

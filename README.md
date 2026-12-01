# dte-sii-cl

**Open-source Python SDK & CLI for Chilean Electronic Invoicing (SII DTE v1.0), Maullín Certification, Purchase/Sales Ledger (RCV), and Mercado Público.**  
*Motor Python AGPL-3.0 para Facturación Electrónica SII Chile (DTE v1.0, XMLDSig, TED PDF417, Certificación Maullín, RCV y Mercado Público).*

Built and maintained by [JBV Ingeniería y Montajes SpA](https://jbvingenieria.cl/). Dual-licensed under **AGPL-3.0** and a **Commercial License** for proprietary/closed-source SaaS deployments.

---

## Features / Capacidades

- **SII DTE v1.0 XML Engine (`dte_sii`):**
  - Document types: `33` (Factura Electrónica), `34` (Factura Exenta), `52` (Guía de Despacho, incl. Res. Exenta SII N° 144/2026 fields), `56` (Nota de Débito), `61` (Nota de Crédito).
  - CAF parsing (`<AUTORIZACION>`) and RSA-SHA1 **Timbre Electrónico (`<TED>`)** generation & verification.
  - **XMLDSig** signing (`C14N` + `rsa-sha1`) for `<DTE>`, `<EnvioDTE>`, `<RespuestaDTE>`, `<EnvioRecibos>`, and `<LibroCompraVenta>`.
  - Strict validation against official SII XSD schemas (`DTE_v10.xsd`, `EnvioDTE_v10.xsd`, `LibroCV_v10.xsd`, `RespuestaEnvioDTE_v10.xsd`, `EnvioRecibos_v10.xsd`).
  - **PDF rendering (`reportlab` + `pdf417gen`)** with real ISO-8859-1 PDF417 barcode stamp.
  - **Maullín Certification CLI (`dte-sii-certificar`):** Stage 1 (`set-pruebas`, `libros`), Stage 2 (`simulacion`), Stage 3 (`intercambio`), live token seed + `QueryEstUp.jws` status check.
- **Chilean Public Connectors (`conectores_chile`):**
  - **SII RCV (`conectores_chile.sii`):** Purchase & Sales Ledger retrieval + 8-day acceptance deadline check (Ley 19.983) + offline sandbox mode.
  - **Mercado Público (`conectores_chile.mercadopublico`):** Daily public tender lookup (`api.mercadopublico.cl`) using `MERCADOPUBLICO_TICKET`.

---

## Installation

```bash
pip install -e .
```

Python `>= 3.10` required.

---

## Quickstart

### 1. Build, stamp, sign, and XSD-validate a Factura Electrónica (33) offline

```python
from dte_sii import (
    CertFirma,
    DocumentoDTE,
    EmisorDTE,
    ItemDetalle,
    ReceptorDTE,
    construir_dte,
    construir_envio_dte,
    validar_contra_xsd,
)
from dte_sii.caf import generar_caf_prueba

emisor = EmisorDTE(
    rut="76.111.111-6",
    razon_social="EMPRESA DEMO SPA",
    giro="INGENIERIA Y SERVICIOS",
    actecos=[620100],
    direccion_origen="AV. EJEMPLO 100",
    comuna_origen="SANTIAGO",
    ciudad_origen="SANTIAGO",
)
receptor = ReceptorDTE(
    rut="76.222.222-1",
    razon_social="CLIENTE DEMO S.A.",
    giro="COMERCIO",
    direccion="AV. CENTRAL 200",
    comuna="SANTIAGO",
    ciudad="SANTIAGO",
)

cert = CertFirma.generar_autofirmado_prueba(rut_firmante="11.111.111-1")
_, caf = generar_caf_prueba(rut_emisor=emisor.rut, tipo_dte=33, folio_desde=1, folio_hasta=50)

doc = DocumentoDTE(
    tipo_dte=33,
    folio=1,
    fecha_emision="2026-12-01",
    emisor=emisor,
    receptor=receptor,
    items=[ItemDetalle(nombre="Servicio de ingeniería", cantidad=1, unidad="SERV", precio_unitario=100000)],
)

dte_xml = construir_dte(doc, caf=caf, cert=cert)
envio_xml = construir_envio_dte([dte_xml], rut_emisor=emisor.rut, rut_envia="11.111.111-1", cert=cert)
validar_contra_xsd(envio_xml, "EnvioDTE_v10.xsd")
```

### 2. Run the Maullín Certification CLI (offline test mode)

```bash
dte-sii-certificar --autofirmado simulacion --out-dir ./out_test
```

### 3. Query SII RCV (Sandbox) or Mercado Público

```python
from conectores_chile.sii import ConectorRCV

rcv = ConectorRCV(sandbox=True)
resumen = rcv.obtener_resumen(rut="76.111.111-6", periodo="202611", operacion="COMPRA")
```

```python
import os
from conectores_chile.mercadopublico import ConectorMercadoPublico

os.environ["MERCADOPUBLICO_TICKET"] = "YOUR_TICKET"
mp = ConectorMercadoPublico()
licitaciones = mp.buscar_licitaciones_dia(termino_filtro="software", limite=10)
```

---

## Running Tests

```bash
python -m unittest discover -s tests -p "test_*.py" -v
```

---

## License / Licencia

Dual-licensed by **JBV Ingeniería y Montajes SpA**:

1. **Open Source (`AGPL-3.0-or-later`):** Free to use, study, modify, and share under the GNU Affero General Public License v3.0 — see [LICENSE](LICENSE). If you run this software as a network service / SaaS / API for third parties, AGPL-3.0 requires you to release the full corresponding source code of your service under the same license.
2. **Commercial License:** Want to embed `dte-sii-cl` in a proprietary / closed-source commercial SaaS or ERP without AGPL-3.0 obligations? Contact `contacto@jbvingenieria.cl` — see [COMMERCIAL-LICENSE.md](COMMERCIAL-LICENSE.md).

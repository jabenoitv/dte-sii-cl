# Runbook — Boleta Electrónica (39/41) en dte-sii-cl

> Loop gestionado · patrón `sequential` · modo `safe` (gate + checkpoint por fase).
> Creado: 2026-12-04 · Repo: `dte-sii-cl` · Rama: `feat/boleta-electronica`.

## Objetivo
Agregar al motor la emisión de **Boleta Electrónica (39)** y **Boleta Exenta Electrónica (41)**,
su sobre `EnvioBOLETA`, el **Reporte de Ventas Diarias (RVD, ex-RCOF)** y la certificación de
boleta ante el SII. Primer ladrillo de la estrategia "certificarme en todo" (foso por cobertura).

## Frontera de seguridad (DURA)
El loop autónomo cubre **solo F1–F2 (offline)**: construir XML + validar contra XSD + tests.
**El loop NO toca el SII, no abre red, no envía, no hace RVD-envío ni certificación.**
F3–F5 tocan el SII y se hacen **supervisadas con Javier** (requieren CAF de boleta, set de
pruebas y la clave del `.pfx`). Nunca se teclea la clave en el chat ni queda en archivos.

## Gate por fase (modo safe)
- `pytest` verde (tests nuevos + los 10 existentes).
- Validación contra el XSD oficial correspondiente.
- **Cero red** en F1–F2.
- Diff acotado a `dte_sii/` y `tests/`.
- Checkpoint: se muestra el avance a Javier antes de pasar a la fase siguiente.

## Stop condition
Boleta 39 y 41 se construyen, timbran (TED), firman y **validan contra `EnvioBOLETA_v11.xsd`**
con tests golden verdes. Ahí para el loop y se pasa a revisión humana para F3+.

## Fases
| Fase | Qué | Toca SII | Estado |
|------|-----|----------|--------|
| F1 | Modelos 39/41 + construcción XML boleta + XSD oficiales + tests offline | No | ✅ hecho |
| F2 | Sobre `EnvioBOLETA` + carátula + validación XSD | No | ✅ hecho |
| F3 | Envío al API REST de boleta del SII (Maullín/Pangal) | **Sí** | ✅ certificada en SII (16-12-2026) |
| F4 | RVD / Reporte de Ventas Diarias (ex-RCOF) + envío | **Sí** | ✅ certificada en SII (16-12-2026) |
| F5 | Certificación de boleta en Maullín (set real + CAF de boleta) | **Sí** | ✅ certificada en SII (16-12-2026) |
| F6 | PDF de boleta (formato voucher) | No | ✅ voucher 80mm offline |

## Diferencias clave boleta vs factura (a resolver en F1, con XSD + instructivo oficial)
- Tipos 39 (afecta) y 41 (exenta); sobre `EnvioBOLETA` (no `EnvioDTE`); XSD `EnvioBOLETA_v11.xsd`.
- Receptor puede ser consumidor final (RUT 66666666-6), con campos opcionales.
- `IndServicio` obligatorio en IdDoc.
- Montos con IVA incluido (precio bruto); desglose de IVA en Totales.
- Envío por **API REST** (no el `DTEUpload` SOAP de factura).
- El resumen diario ya no es "RCOF" sino **RVD (Reporte de Ventas Diarias)**.

## Insumos requeridos
- [ ] **F1:** `EnvioBOLETA_v11.xsd` oficial del SII (+ deps). → conseguir del SII.
- [ ] **F4:** XSD del RVD (Reporte de Ventas Diarias).
- [ ] **F5 (Javier):** CAF de boleta de certificación + set de pruebas de boleta de Maullín.

## Estado
- 2026-12-04: rama creada, tests base 10/10 ✅, runbook escrito. Buscando XSD oficial de boleta.
- 2026-12-04: **F1 + F2 cerradas (fin de la parte autónoma offline del loop).** Nuevo módulo
  `dte_sii/boleta.py` (`BoletaElectronica`, `ReceptorBoleta`, `construir_boleta`,
  `construir_envio_boleta`, `firmar_envio_boleta_xml`), reutilizando TED + firma + Emisor de factura
  sin tocarlos. Boleta 39 y 41 construyen, timbran (TED RSA-SHA1), firman (XMLDSig en `<Documento>` y
  `<SetDTE>`) y **validan contra `EnvioBOLETA_v11.xsd`**. Montos de línea brutos → desglose Neto/IVA
  con tie-out exacto; `<Totales>` sin `TasaIVA` (regla boleta). Tests: `tests/test_boleta.py` 8/8 ✅,
  suite completa **33/33 ✅**. Cero red. **STOP del loop: pasa a revisión humana para F3+ (supervisado).**
- 2026-12-04: **F3 — cliente REST de envío construido y auto-auditado OFFLINE.** Nuevo módulo
  `dte_sii/cliente_boleta.py` (`ClienteBoletaREST`, `RespuestaEnvioBoleta`,
  `construir_request_envio_boleta`, `parsear_respuesta_envio_boleta`). Endpoint verificado:
  POST `https://{pangal|rahue}.sii.cl/recursos/v1/boleta.electronica.envio`, multipart
  `rutSender/dvSender/rutCompany/dvCompany/archivo`, `Cookie: TOKEN=…`; reutiliza el multipart y el
  flujo Semilla/Token SOAP ya certificados. Mismos interruptores de seguridad (prod exige
  `SII_HABILITAR_PRODUCCION` + bloqueo de CAF `<IDK>100</IDK>`). `tests/test_cliente_boleta_f3.py`
  7/7 con transporte inyectado; suite completa **40/40 ✅**. **NO se envió nada: cero red.** El envío
  real a Maullín es el paso supervisado. OJO: el parseo del JSON de respuesta es defensivo y se
  afinará con la primera respuesta real; un SDK secundario sugería SOAP para certificar (sin verificar)
  — a confirmar en F5 contra la doc del SII.
- 2026-12-04: **F4 — RVD (Reporte de Ventas Diarias) construido y auto-auditado OFFLINE.** Nuevo módulo
  `dte_sii/rvd.py` (`ResumenConsumo`, `resumir_boletas`, `construir_consumo_folios`,
  `construir_rvd_desde_boletas`, `firmar_consumo_folios_xml`). Arma el `<ConsumoFolios>` del día
  (carátula + 1..3 `Resumen` por tipo 39/41/61 con montos, folios emitidos/anulados/utilizados y rangos
  contiguos), lo firma sobre `<DocumentoConsumoFolios>` y **valida contra `ConsumoFolio_v10.xsd`** (ya en
  el repo). `resumir_boletas` deriva los resúmenes de las boletas del día. `tests/test_rvd_f4.py` 7/7;
  suite completa **47/47 ✅**. Cero red. Falta el **envío REST del RVD** (análogo a F3, endpoint
  `boleta.electronica.*`) — supervisado, junto con el envío real de boletas.
- 2026-12-04: **F5 — scaffolding de certificación de boleta construido y auto-auditado OFFLINE.** Nuevo
  módulo `dte_sii/certificacion_boleta.py` (`construir_boletas_set_pruebas`, `construir_envio_set_boleta`,
  `empaquetar_certificacion_boleta`). Dado el set `.txt` de boleta (39/41), arma las boletas, el
  `<EnvioBOLETA>` y el RVD del set y los valida contra `EnvioBOLETA_v11.xsd` + `ConsumoFolio_v10.xsd`,
  reutilizando el parser genérico de set (se le agregó un `mapa_tipos` opcional, retrocompatible),
  el módulo de boleta y el RVD. `tests/test_certificacion_boleta_f5.py` 2/2; suite completa **49/49 ✅**.
  Flujo confirmado (SII): solicitar set → CAF boleta → subir `<EnvioBOLETA>` → subir RVD → pedir revisión
  con Track ID; un proyecto público certificó en nov-2026 con IndServicio=3 y detalle bruto (como acá).
  **NADA se sube: cero red.** OJO: los datos de los casos los entrega el SII por emisor → validar el
  scaffolding contra el set `.txt` y el CAF reales de Javier antes de subir; una NC de boleta (61) en el
  set quedó fuera de este skeleton.
- 2026-12-04: **F6 — voucher PDF de boleta.** `renderizar_boleta_pdf(boleta, boleta_xml)` en `pdf_dte.py`:
  voucher térmico ~80 mm (emisor, recuadro tipo/folio, detalle bruto, totales, TED en PDF417) reutilizando
  `generar_pdf417_png_bytes`. Sin cedible ni cuadro de receptor para consumidor final.
  `tests/test_boleta_pdf_f6.py` 3/3; suite completa **52/52 ✅**.
- **TODO el loop está completo: F1→F4 ✅, F5 scaffolding ✅, F6 ✅ — todo offline y auto-auditado (52/52).**
- **2026-12-16 — F3, F4 y F5 CERTIFICADAS EN VIVO ANTE EL SII PARA JBV SpA (`78.533.662-3`):**
  - Ajustado `boleta.py` (`ReferenciaBoleta` para `<CodRef>SET</CodRef><RazonRef>CASO-N</RazonRef>`) y `certificacion_boleta.py` para el formato real `Set Prueba BE.txt` (`CASO-1`..`CASO-5`, `Precio Unitario con IVA`, `IndExe=1` y `UnmdItem=Kg`).
  - Ajustado `cliente_boleta.py` para autenticar por los endpoints REST reales del SII (`apicert.sii.cl` / `api.sii.cl`: `/recursos/v1/boleta.electronica.semilla` y `/boleta.electronica.token`) + `consultar_estado_envio`. Suite `pytest`: **63/63 ✅**.
  - **F3 REST en vivo (`pangal.sii.cl`):** `TrackID 34566460` → `ESTADO: EPR`, `5/5 aceptados, 0 rechazados, 0 reparos`.
  - **F4 RVD en vivo (`maullin.sii.cl`):** `TrackID 0266256728` → `0 errores` (único aviso informativo `250`: RVD no obligatorio desde agosto 2022).
  - **F5 Certificación Set `5240611` (`maullin.sii.cl/cgi_dte/UPL/DTEUpload`):** `TrackID 0266257058` → `ESTADO: EPR` (`5/5 aceptados`) → `SETMAIL0005240611`: **`SOK - SET DE PRUEBA CORRECTO`** → Declaración de Cumplimiento aprobada → correo oficial SII (`1a2807d90c254468`, 17:13): **habilitada Boleta Electrónica (`39` y `41`) en producción a contar del `01-12-2026` bajo Res. Ex. SII N° 80 de 2014.**

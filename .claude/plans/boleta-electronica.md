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
| F3 | Envío al API REST de boleta del SII (Maullín) | **Sí** | 🔨 cliente offline ✅ · envío real supervisado |
| F4 | RVD / Reporte de Ventas Diarias (ex-RCOF) + envío | **Sí** | 🔨 reporte offline ✅ · envío real supervisado |
| F5 | Certificación de boleta en Maullín (set real + CAF de boleta) | **Sí** | Pendiente (supervisado) |
| F6 | PDF de boleta (formato voucher) | No | Opcional |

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
- Pendiente de Javier para F3/F4(envío real)–F5 (tocan SII, supervisados): CAF real de boleta (39/41) de
  Maullín, set de pruebas de boleta, y clave del `.pfx` (nunca en chat).

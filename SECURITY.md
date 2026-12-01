# Security Policy

## Reporting a Vulnerability

If you discover a security issue in `dte-sii-cl` (such as XML canonicalization, XMLDSig signature handling, or credential hygiene), please do **not** open a public issue with sensitive keys or real taxpayer data.

Report responsibly to: `contacto@jbvingenieria.cl`

## Taxpayer Data & Credentials Notice

- Never commit `.pfx` / `.p12` digital certificates, CAF `.xml` folios, SII passwords, or Mercado Público API tickets.
- All unit tests in this repository use synthetic RUTs (`76.111.111-6`, `11.111.111-1`) and ephemeral self-signed test keys.

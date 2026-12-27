# AgilityPortal Memory Index

## Session 2026-12-27 (Teil 3) — i18n + Admin-Panel + Mauroux-Problem
- [x] **Club-Mismatch-Mail dreisprachig (DE/FR/EN)** (commit `48c205a`): Mails jetzt analog Klassenwechsel-Mail in 3 Sprachen
- [x] **Admin-Panel für Club-Mismatch-Liste** (commit `25b450b`): Route `/admin/club-mismatch` mit Filtrier/Pagination, Acknowledge-Button, Recheck-Button
- [x] **Recheck-Button** → Lizenzcheck-Seite des Events (zum Lizenzcheck nochmal durchführen)
- [ ] **Brevo Contacts-API** — Names in Brevo-DB sync (zu AdminPortal absprechen): Übergeben `recipient.name` im Mail-Header, aber Brevo-Datenbank leer. Braucht `PUT /v3/contacts` im AdminPortal-Proxy
- [x] **Mauroux-Problem identifiziert** (`reference_mauroux_problem_multiple_handlers_same_email`): Mehrere Handler unter gleicher E-Mail-Adresse — Lizenzcheck-Mails können mehrdeutig sein. Status: **Monitoring**, erst reagieren wenn echtes TKAMO-Error

## Referenzen
- [Mauroux-Problem: Mehrere Handler unter einer E-Mail](reference_mauroux_problem_multiple_handlers_same_email.md)

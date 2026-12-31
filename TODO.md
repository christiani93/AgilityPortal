# AgilityPortal — Offene Punkte

## Session 2026-12-31
- [x] **Richter bei gemischten Open-Blöcken fix** (`b90d6ae`, LIVE): `schedule_block_add`
      setzte den Richter nur am EventRun; gemischte Open-Blöcke (Kat/Klasse NULL) finden
      keinen Lauf → Richter ging beim Anlegen verloren. Jetzt direkt am Block
      (`ScheduleBlock.judge_id`), analog zur bereits korrekten `schedule_block_set_judge`.
      Regressionstest ergänzt. (Bereits ohne Richter angelegte Blöcke: nachträglich via
      Zeitplan-Dropdown setzbar, kein Backfill nötig.)
- [ ] **⚠️ Vorbestehende Test-Flakiness (reihenfolgeabhängig, NICHT durch obigen Fix):**
      Volle Suite = **6 failed / 446 passed** auf main (ohne meine Änderungen), aber die
      betroffenen Tests (`test_schedule_mixed_run_planning.py::test_insert_fully_mixed_block`,
      `::test_insert_per_category_open_block_and_dedup` u.a.) passen **einzeln grün**. Also
      State-Leak zwischen Tests (Pollution), keine echten Produkt-Bugs. Erklärt die
      Diskrepanz zum „451 grün" vom 29./30.12. (andere Reihenfolge/Timing). `test_club_
      schedule_visibility.py` (aus `2b8291d`) als direkter Verursacher ausgeschlossen (2er-
      Kombi grün). Zu untersuchen: welche Datei leakt (z.B. monkeypatch/Modul-Cache ohne
      Teardown) — braucht Test-Reihenfolge-Bisect.

## Session 2026-12-30 — Warteliste Teil 2 + SEO + ProxyFix (ALLE LIVE)
Details Memory: `project_waitlist_part2_implementation_plan`, `project_seo_search_visibility`, `reference_live_json_judge_and_public_routes`.
- [x] **Warteliste Teil 2 LIVE** (`871d32c`, Migr. `waitlist02`): Hard-Stop + 85%-Warnung (`capacity_warning_sent_at`),
      Überbuchung→WAITLIST auto im Anmelde-Flow, Admin-UI `/club/events/<id>/waitlist` (bestätigen/ablehnen/First-come/Los/Nachrücken),
      Zuteilungsmail QR+Zahlungsfrist (`send_registration_confirmation(reg, force_payment=True)` + `Event.payment_deadline_days`).
      `registration_service.py`: capacity_state/should_waitlist/maybe_send_capacity_warning. i18n fr/en (28 msgids). 16 Tests.
- [x] **SEO LIVE** (`27ff612`+`ac43176`): `/robots.txt`+`/sitemap.xml` (`routes_seo.py`, Blueprint `public_seo_bp`),
      Meta/OG/canonical-Blocks in base.html, SportsEvent-JSON-LD auf `/events/<id>`. `_scheme='https'` in SEO-URLs.
- [x] **ProxyFix global LIVE** (`d0c1d4e`, `app/__init__.py`): löst http-hinter-Reverse-Proxy → alle `_external`-URLs
      (QR-Mail-Links, Newsletter-Confirm) jetzt https. HostPoint SETZT X-Forwarded-Proto (empirisch bestätigt).
- [ ] 🔶 **Google Search Console einrichten (nur Chris):** Property `portal.z-b.tech` + Sitemap `https://portal.z-b.tech/sitemap.xml`
      submitten. Das ist der Schritt, der tatsächlich in den Google-Index bringt. Ggf. Anleitung von Claude anfordern.
- [ ] Optional/Phase 3 Warteliste: Reminder-Mail vor Zahlungsfrist, optionaler Auto-Storno bei Nicht-Zahlung, CSV-Export der Warteliste.
- [ ] Optional: dedizierte Marketing-Startseite (aktuell ist `/` login-gated Dashboard, SEO-Landing = `/events`) — Scope mit Chris klären.
- [x] **Richter im öffentlichen live.json** (`9d85242`, LIVE): `judge_ais_id`/`judge_name` jetzt pro
      Zeitplanblock in `/club/api/events/<id>/live.json` (vorher NUR im organisator-internen
      export.zip — meine frühere Notiz „stehen BEREITS drin" war falsch, Peer code-8f hat korrigiert).
      Über `block.judge` abgeleitet (EventRun ODER direkter Richter), null-sicher. Prod-verifiziert an
      Event 57 (`3995 / "Anna Schönenberger"`). AgilityEvents (code-8f) verdrahtet es in die Block-Titel.


## Session 2026-12-29 (Teil 2) — Gemischte Open-Läufe (Zeitplan + Software) + Warteliste-Einstellung
Details Memory: `project_open_best_of_day_sunday`, `reference_mixed_open_run_export_import_gap`, `project_registration_waitlist_overbooking`.
- [x] **Gemischt-Achsen (Kat/Klasse unabhängig NULL) + `EventRun.label_suffix` LIVE** (`cb00181`, Migr. `runsuffix01`):
      „— Alle Kategorien (gemischt) —" + Checkbox „Klassen gemischt" → Open Best of Day pro Kategorie; Ein-Klick-Button L/I/M/S.
- [x] **Button generisch** (`3eadef3`): freier Zusatz (z.B. „Januarloch") statt fix „Best of Day".
- [x] **Gemischte Läufe im Zeitplan einplanbar** (`3aeea36`): `unscheduled_runs` zeigt sie, `schedule_block_add` NULL-sicher,
      Teilnehmer summiert über NULL-Achse, gemischte Blöcke ohne Einzel-Lauf-Link → Richter am Block.
- [x] **Portal-Export für Software** (`ea3a8e3`): `EventRun.schedule_display_name` = Format **„<Zusatz> Open <Kategorie> alle Klassen"**
      (Zusatz ohne Klammern); runs.json bekommt `label_suffix`+`display_name`, schedule.json Run-Blöcke bekommen `title`.
- [x] **Warteliste-EINSTELLUNG LIVE** (`5bc4a9b`, Migr. `waitlist01`): `ConfirmationPolicy.AFTER_DEADLINE` + `RegistrationStatus.WAITLIST`
      (3 MySQL-ENUM-Spalten erweitert), wählbar Veranstalter-Default + pro Event; `Event.defers_payment_until_deadline`;
      bei AFTER_DEADLINE **kein QR** in der Eingangsbestätigung. 435 Tests grün.
- [ ] 🔶 **AgilitySoftware: Open-Läufe-Import — EXE-Rebuild + Freigabe durch Chris offen.** Code im Working-Tree umgesetzt
      (`routes_events.py`: `_apply_eventexport_open_runs` + `_open_run_display_name`; Run-Block übernimmt exportierten `title`),
      10/10 eigene `tests_pure`-Tests grün, **NICHT committet/gebaut**. ⚠️ AgilitySoftware-Working-Tree hat viel fremde WIP +
      1 vorbestehenden UNRELATED Testfehler (`test_fr_formulaire::test_collect_row_blanks_sentinel_penalty_on_dis`).
      Nach Freigabe: Build aus `installer\AgilitySoftware.spec` + Smoke-Test Paket-Import mit Januarloch-Open.
- [ ] 🔶 **Warteliste Teil 2 (aktive Mechanik) — braucht 5 Design-Entscheidungen von Chris** (Soft-Limit vs. Hard-Stop,
      Auswahl manuell/First-come, Nachrücken, Zahlungsfrist, Ebene). Überbuchung→WAITLIST automatisch, Auswahl-UI nach
      Anmeldeschluss, Zahlungsmail bei Zuteilung, Absage-/Nachrück-Logik. Sinnvoll gekoppelt an 403-Gate-Öffnung.

## Session 2026-12-28/29 — QR-Fix + Mehrfach-Anmeldung + Sammel-Mail + i18n
Details Memory: `project_qr_payment_in_confirmation_mail`, `project_portal_registration_invoicing_requirements_20261102`.
- [x] **QR-Scan-Bug GELÖST** (`2291e13`), von Chris mit PostFinance abgenommen (IBAN+Betrag+Zweck gelesen).
      ROOT CAUSE: SPC-Payload nutzte **kombinierte Adresse Typ „K"** — SIX abgeschafft 21.11.2025,
      PostFinance verarbeitet K nur bis 21.11.2026 → nach Stichtag liest die App die Rohdaten (OpenCV OK),
      lehnt aber die Spec-Validierung ab (Anzeige „2.1192"). Fix: **strukturierte Adresse Typ „S"**.
      **Merksatz: Swiss-QR immer Typ S; QR-IBAN (IID 30000–31999) ⇒ QRR, normale IBAN ⇒ NON.**
- [x] **Prod-Testdaten gelöscht** (Club ZZTESTQR, Organiser 512, Event 61, Reg 3369, Dog 1269) —
      Person `christiani93@gmail.com` (id 1148) BEHALTEN (echtes Konto).
- [x] **Mehrfach-Hunde-Anmeldung LIVE** (`005bb77`): `event_view` zeigt eine Hunde-Tabelle, pro Hund
      Checkbox+Klasse+Läufer-Dropdown+Läufigkeit → ein Vorgang = mehrere Registrations. Läufer je Hund
      vorbelegt = Besitzer (DogOwner). **Löst Mauroux** (Familie teilt 1 Konto). Legacy-Einzel-POST gültig.
- [x] **Sammel-Bestätigungsmail + Gesamt-QR LIVE** (`eeb59bf`): Batch gruppiert nach Empfänger-E-Mail →
      1 Mail mit 1 Gesamt-QR (Summe) statt n. Route `/pay/qr/batch/<token>.png`,
      `registration_confirmation_batch.html`.
- [x] **i18n fr/en** der neuen Anmelde-UI (16 msgids, fuzzy-frei; KEIN `pybabel update`).
- [ ] 🔶 **403-Gate öffnen = nächster grosser Schritt:** `event_view` in `app/blueprints/club/routes.py`
      (`if not current_user.is_superadmin and not event.is_test: abort(403)`) für echten Self-Service bei
      veröffentlichten Turnieren. Zieht Zahlung/Lizenzcheck/Bestätigungs-Policies nach sich. (ersetzt den
      alten Block „Self-Service-Anmeldung testen" unten.)
- [ ] Optional: Lizenzcheck-Mail künftig konkreten Läufer+Hund benennen (Mauroux-Mehrdeutigkeit); in der
      Anmelde-UI + Sammel-Mail ist der HF je Hund bereits sichtbar.

## Session 2026-12-27 (Teil 4) — i18n + Admin-Panel + Brevo-Sync + Crash-Sweep
- [x] **Club-Mismatch-Mail dreisprachig DE/FR/EN** (`48c205a`) analog Klassenwechsel-Mail.
- [x] **Admin-Panel Club-Mismatch** (`25b450b`/`83d4fa5`): `/admin/club-mismatch` (ADMIN_KEY-geschützt),
      Liste offener `club_mismatch_acknowledged=False`, Acknowledge-Button (POST `/resolve` via X-Admin-Key),
      Recheck-Button → `club.event_lizenzcheck`. Neue Datei `app/blueprints/admin/routes_club_mismatch.py`.
- [x] **test_mode-Checkbox entfernt** (`41d4765`): `test_mode=False` hardcodiert, Idempotenz-Keys immer aktiv.
- [x] **Brevo Namens-Sync (AdminPortal `7881dd8`)**: nach `/api/mail/send` → `brevo.upsert_contact()`
      (FIRSTNAME/LASTNAME aus `to_name.split`, list_id=4). Fehler blockieren Mailversand nicht.
- [x] **Crash-Sweep**: 62 AgilityPortal-Crashes (Alembic-Graph-Problem, ImportError FlaskLoginUser +
      fehlende Spalte `club_mismatch_acknowledged`) als resolved markiert. Token-Zugriff dokumentiert
      (Memory `reference_crash_api_access`). **Regel: nur markieren wenn abgearbeitet.**
- [~] **QR-Zahlcode in Bestätigungsmail** → siehe Session 2026-12-28 unten (implementiert+deployed,
      Scan-Bug offen). Memory `project_qr_payment_in_confirmation_mail`.

## Session 2026-12-28 — Swiss-QR-Zahlcode + Testsuite grün
Details Memory: `project_qr_payment_in_confirmation_mail`, `reference_agilityportal_deploy`.
- [x] **Swiss-QR-Zahlcode Phase 1 IMPLEMENTIERT + DEPLOYED** (`c8034c5`/`2592646`/`42ada64`, Migr. `qrpay01`
      = merged zugleich Heads `clubmismatch01`+`reg_confirm_01`). Organiser-Bankfelder (iban/creditor_*) +
      `has_payment_qr`, `swiss_qr.py` (SPC v0200, Adresse „K", Ref NON, qrcode+Pillow), `payment_qr.py` +
      öffentliche Route `/pay/qr/<token>.png` (itsdangerous-signiert; gehostetes PNG, da Gmail kein Data-URI/
      SVG rendert), dreisprachiger Bank-/QR-Block in `registration_confirmation.html`, `qrcode==7.4.2` in
      requirements. Payload byte-identisch mit Referenz-Lib `qrbill` verifiziert.
- [x] 🟢 **QR-Scan-Bug GELÖST (28.12.)** — war Adresstyp „K" (seit 21.11.2026 von PostFinance nicht mehr
      verarbeitet) → Fix Typ „S" (`2291e13`), von Chris mit PostFinance abgenommen. Siehe Block oben.
- [x] **Prod-Testdaten gelöscht (28.12.)** — Club ZZTESTQR / Organiser 512 / Event 61 / Reg 3369 / Dog 1269.
- [x] **Testsuite grün: 418 passed / 0 failed** (`2592646`). 10× 403 waren falscher Admin-Key im conftest
      (`test-admin-key-123` → `dev-admin-key` angeglichen), 5× lizenzcheck entpackten 3 statt 4 Werte. Alte
      „13-Fehler"-Baseline obsolet.
- [x] **Zeitplanversand-Testmail** erfolgreich an christiani93@gmail.com (Proxy→Brevo, `provider=proxy`).


## Session 2026-12-27 — Crash-Incident-Fix + SAO-Modul
Details Memory: `reference_alembic_graph_corruption_and_stale_migrations`, `reference_sao_reglement`,
`feedback_check_crashes_after_deploy`.
- [x] **465 Portal-Crashes behoben** (`98bdbb3`+`ca0f613`): Alembic-Graph war kaputt
      (dangling `f7a8b9c0d1e2` nach Edelweiss-Revert + Multi-Head) → `flask db`-Befehle starben
      → Prod hing still auf `tkbem01`, Code erwartete `events.organiser_id`/`evaluations`.
      Fix: dangling repoint + `merge01`-Merge + `wm_quali_01` MariaDB-fix → alle Migrationen
      nachgezogen (org003: 449 Organisers). Alle Crashes resolved.
- [x] **SAO-Modul (Swiss Agility Open, Ü55/Ü65) FERTIG + DEPLOYED** (`35421c1`, Migr. `sao_01`):
      FCI-Senioren nach WMQ-Muster (Portal rechnet NICHT). Model `SaoRanking`+`age_bracket`,
      `SaoValidator`, Admin+Public-Routes, 4 Templates, Nav-Link, 10 Tests grün. E2E auf Prod
      verifiziert (Import→Review→Approve→Public→CSV). **Deploy-Crash-Check: 0 echte Crashes.**
- [ ] **SAO E2E mit echten TKAMO-Daten** am Eventtag (Chris liefert PDF/CSV). Analog WMQ.
- [x] **Teilnehmeranmeldung V1 — Teil 1 DEPLOYED** (`09cb2dd`, Migr. `reg_confirm_01`):
      Bestätigungs-Policy (AUTO|ON_PAYMENT) pro Veranstalter (`Organiser.default_confirmation_policy`)
      + Event-Override; AUTO→sofort bestätigt+Mail, ON_PAYMENT→offen bis Veranstalter bestätigt
      (confirmed_at/paid_at+Mail). Adaptive dreisprachige Mail (eingegangen vs. bestätigt +
      Zahlungsinfos). Veranstalter-Einstellungsseite `/club/organisers` (erweiterbar, Superadmin
      sieht alle). Provider-neutrale `mailer`-Schicht (smtp|proxy). E2E verifiziert, 0 Crashes.
- [x] **Mailversand-Architektur geklärt mit AdminPortal:** Mail-Proxy `POST admin.z-b.tech/api/mail/send`
      (Bearer WEBSITE_API_TOKEN=PORTAL_API_TOKEN) → Brevo, Absender anmeldung@news.z-b.tech,
      FREE 300/Tag (Newsletter teilt sich das Kontingent → 429/502 = „morgen weiter"). Proxy live
      (AdminPortal `a8c8aa5`). Memory `reference_portal_mail_via_adminportal_proxy`.
- [x] **Brevo-Proxy aktiv:** `MAIL_PROVIDER=proxy` in Prod gesetzt, Fix `b0cde51` (MAIL_PROVIDER
      wurde nie in app.config kopiert), Testmail an christiani93@gmail.com verifiziert angekommen.
- [x] **Teil 2 (Massenmails) DEPLOYED** (`7c6292e`, gated AUS): Startnummern + Zeitplan, Vorschau→
      Freigabe, Auto-Links, nur bestätigte Event-Teilnehmer (dedup), Budget/502-Pause+Idempotenz,
      **Zeitplan-Mail mit erster Briefingzeit pro Klasse** (Prod-verifiziert Event 50: Kl.1 07:30/
      Kl.2 09:35/Kl.3 12:50, 127 Empfänger). `event_schedule_info.py`, 3 Tests grün.
- [ ] **Massenmail scharf schalten:** `ENABLE_ORGANIZER_BULK_EMAIL=1` in Prod + kontrollierter
      Erst-Versand (kleines/Test-Event) bevor an ein 100+-Event (Budget 300/Tag beachten).
- [x] Klassenwechsel-Mail (routes_lizenzcheck) auf Proxy (mailer) umgestellt — beide Varianten
      (Single + Multi), idem-Keys + Tags. Unused flask_mail/mail-Imports entfernt.
- [x] **Lizenzcheck Verein-Mismatch-Benachrichtigung DEPLOYED** (`f8c336b`, Migr. `clubmismatch01`):
      TKAMO-„stimmt nicht mit Hundeführer überein"-Zeile → Mail an HF (1x/Email, alle Hunde gebündelt),
      2 Buttons (TKAMO aktualisiert → Flag / Portal anpassen → Link). Flag `club_mismatch_acknowledged`
      (filterbar). Beide Parser-Pfade. Memory `reference_lizenzcheck_club_mismatch`.
- [x] TKAMO-Verein-Hinweis im Anmeldeformular (event_detail Quick-Add) ergänzt (`1284deb`).
- [x] **Brevo Contacts-Sync (AdminPortal)** (`7881dd8`): Nach Mail-Versend sync `FIRSTNAME`/`LASTNAME` zu Brevo-Datenbank (via `brevo.upsert_contact`).
- [x] **Lizenzcheck Teil 2 — Parser-Fixes + Test-Modus + separate Boxen DEPLOYED** (`9fe226a`→`fa9d2ab`):
      - Club-Mismatch- & Klassen-Mails **getrennt** (Parser geben 4. Wert `club_mismatch_emails` zurück;
        blaue `bg-info`-Box vs. gelbe Klassen-Box). Vorher vermischt unter „Klassen-Bestätigung".
      - **Klassencode-Parser flexibel** `[SMIL][0-9|A-Z]`: „LA" = Large-**Anfänger** (nicht Advance; Klasse A
        gibt's nicht mehr), „L1" = Klasse 1. Alte Regex `([SMIL])(\d)` matchte „LA" nicht → keine Mail.
      - **Lizenz-Zusatz** „Lizenz 1 Lord" → nur erstes Wort `.split()[0]` (DB kennt nur „1").
      - **Test-Modus-Checkbox** im Result-Formular (Form-Feld, NICHT Query — Route ist POST-only,
        `?test_mode=1` gibt „Method Not Allowed"). Aktiv → Timestamp an idem_key → Mail bei jedem Test neu.
      - Club-Name in Club-Mismatch-Mail aus `Club.vereinsnummer` statt Veranstalter-Club.
      Memory `reference_lizenzcheck_club_mismatch` (Abschnitt „Session 27.12. Teil 2").
- [x] **test_mode entfernt** (`41d4765`): Test-Modus-Checkbox aus Formular entfernt, `test_mode=False` hardcodiert. Idempotenz-Keys immer aktiv.
- [x] **Club-Mismatch + Klassenwechsel-Mails i18n DE/FR/EN** (`48c205a`): Beide Mails jetzt dreisprachig (Vorbild: `registration_confirmation.html`).
- [x] **Club-Mismatch Admin-Panel + Recheck** (`25b450b`/`83d4fa5`): Route `/admin/club-mismatch` mit Acknowledge-Button + Recheck-Button (zur Lizenzcheck-Seite).
- [x] **Mauroux-Problem GELÖST (28.12.)** — ein Konto kann mehrere Läufer führen (`people.account_user_id`,
      „Meine Läufer"), und die neue Mehrfach-Hunde-Anmeldung legt jeden Hund beim richtigen Besitzer-Läufer an;
      die Sammel-Mail listet den HF je Hund. Restoffen nur: Lizenzcheck-Mail-Wortlaut (optional, s. Block oben).
- [ ] **Veranstalter-Management im AdminPortal** prüfen/vervollständigen (Anlegen/Bearbeiten/Club-
      Zuordnung). Aktuell nicht dringend (nur SwissDogarena/Aarental). Memory `reference_organiser_management`.
- [ ] Self-Service-Anmeldung für normale Konten öffnen (heute superadmin-only bei echten Turnieren,
      nur `is_test=True` offen) — Produktentscheid, s. Block „Self-Service-Anmeldung testen" unten.
- [ ] **Deploy-Script härten** (DRINGLICHER nach 27.12.-Incident: Multi-Head ließ neue Migration still
      aus → Massen-500): `flask db current` == `heads` prüfen, laut fehlschlagen; nach Deploy mit neuer
      Migration IMMER `flask db upgrade heads` + 500er-Check.

## Session 2026-12-26 (Teil 2) — WMQ-MVP + Veranstalter Phase B
Details Memory: `project_tkamo_wm_quali`, `organiser-model-phase-ab`, `reference_agilityportal_supervisord_logs`.
- [x] **WMQ-MVP Phase A+B DEPLOYED** (`c2e7de6`/`a58ddf0`/`2e6519c`/`8b55e02`, Migr. `wm_quali_01`):
      Reine Kontroll-/Validierungs-Ebene — Portal rechnet NICHT, TKAMO rechnet („nur Quali, nicht
      WM selber"). Import CSV/JSON → Validierung (≤5.99 FP, Dupes, max 100 Quali + max 3 Reserve/Kat)
      → Review (Filter/Pagination/Approve/Revoke) → Approve → Public `/wm-quali/<season>` → CSV-Export.
      Admin-Dashboard `/admin/wm-quali`, Nav-Link in `base.html` („🌍 Qualifikationen", superadmin-only).
- [x] **Veranstalter Phase B KOMPLETT** (`44ac034`): Tranche 2 (7 Read-Accesses →
      `organiser_club_id_compat` in routes_cups/routes_website_sync/event_info.html). Tranches 3+4
      entfallen — nur noch bewusste Legacy-Schreibzugriffe (commands.py, template_service.py, form.html).
- [ ] **WMQ End-to-End-Test** mit echten TKAMO-Daten am Eventtag (Chris liefert PDF/CSV dann).
- [ ] **SAO/SO-Modul** (Swiss Agility Open, Ü55/Ü65 Alters-Event) nach gleichem Muster wie WMQ.
      Deadline für WMQ+SO: **13.03.2027**.

## Session 2026-12-26 — Edelweiss-Vorbereitung (Event ab 8.1.2027)
Details Memory: `project_edelweiss_reglement`, `project_agilitysoftware_pending_next_build`.
- [x] **✅ RICHTUNGSENTSCHEID EDELWEISS: (A) Klassisch 2026** (Chris bestätigt 26.12.). Rückbau
      DEPLOYED (`71e9bc9`): 4 Final-Runs zu Template ID 3 zurückgeführt, `routes_team_challenge.py`
      + Team-Challenge-Migration + Templates/Tests gelöscht, Prod-Deploy erfolgreich. 2026er-Format
      gilt weiter (Who-can-beat-the-judge-Preisliste + Einzel-Agility-Final pro Grösse).
- [x] **AgilitySoftware Build #10 DEPLOYED** (Head `9f25553`): gebaut + Smoke-OK, in OneDrive-`dist\`
      (verteilt sich selbst via Netzwerk-Laufwerk auf die anderen Rechner). Bündelt TKAMO-2027
      #1 Lizenzcheck-8-Spalten/Email + #3 Resultat-Export Agility/Jumping + R-04 Zahlenformat +
      champions.json-Export + Working-Tree #2–#8. Nächster Test-Event: Edelweiss ab 8.1.2027.

## Session 2026-12-12 (Teil 2) — TKAMO-Läufe-Generator + Sonderwertungen-Design
Details Memory: `reference_tkamo_run_generation`, `project_event_evaluations_toggle`.
- [x] **TKAMO-Läufe-Generator DEPLOYED** (`e37de8c`): Button „Läufe aus TKAMO erstellen"
      (`event_runs_from_tkamo`), Kreuzprodukt Kategorien(`S1…L3`)×Disziplinen, dedupt.
- [x] **Open-Fix DEPLOYED** (`7048907`): Open = normaler Lauf PRO Kat/Klasse (wie Agi/Jump);
      Best-of-Day NIE auto-generiert (eigenständig in Beschreibung).
- [x] **Bemerkungen-Feld DEPLOYED** (`f385ed5`, Migration `tkbem01`, `events.tkamo_bemerkungen`):
      TKAMO-„Bemerkungen" mitgeladen + auf Event-Detailseite angezeigt (Freitext, nicht in Läufe).
- [x] **Sonderwertungen pro Event toggeln PHASE 1 DEPLOYED** (`e85f1bc`, Migration `eval01`):
      - Spalte `events.evaluations` (nullable Text, kommagetrennt)
      - Checkbox-Gruppe im Event-Form (Superadmin-only): SKBS-SM, FMBB-Quali, BCCS-SM
      - Methode `Event.has_evaluation(code)` mit Fallback auf `type` (Abwärtskompat)
      - Gating-Refactor in event_live_json/results_print/shareable_links (~10 checks)
      - Automatik „skbs_sm⇒FMBB" entfallen (muss explizit angekreuzt werden)
- [ ] Optional: „Sonstiges Spiel / Autre jeux" (TKAMO-Wettbewerb, z.B. AIS 12356) als Open-Läufe
      interpretieren? Aktuell bewusst ignoriert (nur wörtliches „Open" erzeugt Open-Läufe).

## Session 2026-12-12 — AgilitySoftware-Integration + Gemischt (4 Deploys live)
Details Memory: `project_portal_mixed_class_open_runs`, `project_adminportal_software_integration_gate`,
`project_portal_event_prepare_wizard`.
- [x] **#1 „Gemischt" Phase 1 DEPLOYED** (`a288ff4`, Migration `mixed01`): `event_runs.category`/
      `class_level` nullable; gemischte Läufe („Open Best of Day") eintragbar; NULL-safe überall.
      OFFEN: **Phase 2** (AgilitySoftware materialisiert Open-Lauf aus `registrations.json`,
      analog Tunnel-Merge — ein Open-Lauf über alles vs. pro Kategorie mit Chris klären; EXE-Build).
- [x] **Freischaltungs-Liste DEPLOYED** (`055dfec`): `/club/reservations/ready` (superadmin) listet
      AdminPortal-Reservationen (Gate `auswertungssoftware=1 AND confirmed AND portal_ready=1`),
      verlinkt aufs Turnier-Eröffnen. Resilient (raw SQL cross-schema, shared MySQL).
- [x] **Reservation-Rücklink DEPLOYED** (`41aa923`): Eröffnen aus Reservation setzt `event.reservation_id`
      + PATCH `portal_event_id` ans AdminPortal (`link_existing_reservation`).
- [x] **Turnier-vorbereiten-Checkliste DEPLOYED** (`54ae740`, Migration `chk01`): Checklisten-Karte
      auf Event-Detailseite + hartes Export-Gate in `event_export_zip` (PFLICHT: Grunddaten+AIS/
      Läufe/≥1 Richter/Zeitplan), `?force=1`-Superadmin-Override, `portal_prepared`-Rücklink ans
      AdminPortal. Status abgeleitet (`app/services/event_checklist.py`), Spalte `events.checklist_skipped`.
- [ ] **End-to-End-Durchstich an Reservation 66** (Test-Reservation im shared MySQL, bleibt offen):
      Liste → eröffnen → Checkliste → Export-Gate → `portal_prepared`. Chris sieht Checkliste an;
      Feinschliff (Reihenfolge/Pflicht-optional/Texte) nach seinem Feedback.
- [ ] **Mini-Fix (optional):** `event_new` speichert `special_ruleset` beim Anlegen NICHT (nur
      `event_edit`). „Turnier eröffnen" erzeugt immer ein normales Turnier. Persistieren oder
      Dropdown beim Anlegen ausblenden — Chris entscheidet.

## Session 2026-12-11 — Deploys + Entscheide (Details Memory MEMORY.md-Aktiv-Eintrag)
Alle Portal-Commits LIVE: Lauf-Anlegen Mehrfach-Klassen+Final-Flag (`2a3b657`),
live.json AgilityEvents-Felder (`e1105b1`), SKBS/FMBB-Druckseite (`dae3548`),
Admin-TV-Seiten-Crashfix (`d328eab`), Startlisten-Per-Klasse-Link (`d6b3a9c`),
Titelverteidiger-Carryover (`9b7b918`), champions.json-Import (`1b18d95`).
- [x] **Self-Service-Anmeldung** — ENTSCHEID Chris 11.12.: **bleibt** superadmin-only
      (keine Änderung; A/B/C nicht mehr vorschlagen).
- [x] **#2 HCS-/Cup-Gesamtwertung-PDF** — DEPLOYED (`702ced8`). fpdf2-Querformat, Spalte je
      Meeting+Total; Admin-Route `cups_admin.cup_standings_pdf` + Button + öffentliche Route
      `public_cups.cup_standings_pdf` (nur bei Punktewertung, sonst 404). `app/services/cup_standings_pdf.py`.
- [x] **SW-Guide M-10 Tierschutz-Teilnehmerliste** — DEPLOYED (`6a9881c` + fr/en-i18n `6d71662`).
      CSV je Event `club.event_tierschutzliste_csv` (Person+Adresse+Nationalität+Chip, FOREIGN/Oldie
      INKLUSIVE, nach Person gruppiert). Kein Migration (liest M-03-Spalten + `dogs.microchip`).
      → **Portal/SW-Guide-SWG-M damit komplett** (offen nur M-02 ab 2028).
- [x] **R-04 TKAMO-Zahlenformat** — Punkt + 2 Dezimalstellen, Null=`0.00`, Fehler/Verweigerung
      ganzzahlig (Chris-Interpretation am System). AgilitySoftware Working-Tree (`routes_print.py`
      tkamo_export) + 4 Tests → bündelt mit nächstem EXE-Build.
- [x] **#1 Portal-Klasse „Gemischt"** — Phase 1 DEPLOYED 12.12. (`a288ff4`/`mixed01`), s.
      Session-2026-12-12-Block oben. Phase 2 (Software) offen.
- [ ] **#3 Champion-Automatik — Software-Hälfte** + **R-04**: beide im AgilitySoftware-Working-Tree,
      Portal-Seite LIVE. Chris-Entscheid 11.12.: **bündeln statt separat swappen** (Build aus Spec
      verifiziert baubar+smoke-ok, SHA `BE9C87A9…`; Test-EXE verworfen). Geht mit nächstem regulären
      EXE-Build live. Memory `project_agilitysoftware_pending_next_build`.

## Session 2026-12-06 — 2027-Weisungen + SW-Guide + Newsletter (3 Portal-Deploys)
Details Memory: `project_tkamo_weisungen_2027_adjustments`, `reference_sw_guide_compliance_matrix`,
`reference_newsletter_doi`, `reference_agilityportal_deploy`.
- [x] Portal-Crashes gesichtet: 8 offen → 0 (kein echter offener Bug, alle resolved markiert).
- [x] **SW-Guide M-01** WKO-Bestätigung im Anmeldeprozess — DEPLOYED (`ad5a663`/Migration `wko001`).
- [x] **SW-Guide M-03** Mikrochip-Pflicht (Erfassungspunkt, DB nullable) + Person Adresse/
      Nationalität (IOC-Dropdown) — DEPLOYED (`c77ad5d`/Migration `m03001`).
- [x] **Newsletter-Double-Opt-in** (Anfrage AdminPortal/Brevo) — DEPLOYED (`bc4c504`/Migration
      `nl001` idempotent). End-to-End verifiziert (Sync→Brevo-Liste #4). Kette live.
- [x] TKAMO-2027 #2 (Auf-/Abstieg = nur TKAMO, kein Code) + #4 (SCT-Rechenkern verifiziert konform).
- [x] **TKAMO-2027 #1 Lizenzcheck gehört real aufs PORTAL (= M-04):** Portal-Lizenzcheck-CSV
      (`club/routes_lizenzcheck.py`) exportiert bereits 8 Spalten inkl. HF-Mail
      (`event_lizenzcheck_csv`/`club_lizenzcheck_multi_csv`) und überspringt FOREIGN + Oldies
      (`_lizenzcheck_rows`, Oldie-Signal via `Dog.is_oldie` aus der oldie01-Migration — Blocker
      aufgelöst). Live.
- [x] **SW-Guide M-10** Tierschutz-Teilnehmerliste — DEPLOYED 11.12. (`6a9881c`, s.o.). Offene
      Minor-Sub-Punkte bleiben: `HandlerForm` (weitere Läufer) hat Adresse/Nationalität noch nicht;
      AOA-Import hat keine Adress-/Nat-Spalten und erzwingt Chip nicht (mappt ihn nur).
- [x] **AgilitySoftware EXE-Build** mit den 2027-Fixes #1 + #3 — erledigt via Build #9 (12-07, SHA
      `D98833F8…`, live). Nächster Build bündelt R-04 + champions.json (s. Kopf-Abschnitt).
- [ ] **Portal-Klasse „Gemischt"** für Open-/gemischte Läufe (Wunsch 06.12.) — Design offen
      (`category`/`class_level` NOT NULL blockt heute). Memory `project_portal_mixed_class_open_runs`.
- [x] SKBS-SM-Quali-Druckseite deployed (11.12.): event_results_print zeigt jetzt dieselben
      SKBS-SM-Quali-/Finalisten- + FMBB-Ranglisten wie die Live-Seite (seit 04.12. live). Helper
      `_finalist_result_classes`/`_fmbb_runs_for_import` aus event_live_json gezogen, von beiden
      Routen genutzt; `skbs_quali_classes` neu (Large-only Quali). Tests
      `test_public_sm_fmbb_live.py` (7, grün).

## Session 2026-12-04 — Live-Ranglisten + PDF-Fixes DEPLOYED + Folge-ToDos
Details Memory `reference_resultpdf_dedup_run_name` / `reference_portal_live_sm_fmbb_rankings`.
- [x] Live-Seite zeigt SKBS-SM- + FMBB-Rangliste (`29ee59d`). ResultPDF-Dedup-Fix `run_name` (`5f9e5aa`).
- [x] BCCS-Events 34/35: fehlende Lauf-PDFs + Kombiranglisten (`discipline="kombi"`) nachgeladen.
- [ ] **Nach Abschluss von Event 37/38 (dieses WE):** die bei der Abschlussmeldung erzeugten
      SKBS-/FMBB-PDFs erscheinen auf dem Portal → **code-d1 Bescheid geben**, damit sie
      `refresh_portal.py --force` fuer die (finalen) Events laufen laesst (Webseite
      agilityevents.xahizivi.myhostpoint.ch liest live.json `pdfs[]`; ihr Cron zieht finale Events nicht nach).
- [x] HCS-/Cup-Gesamtwertung als per-Event-PDF — gebaut+deployed 11.12. (`702ced8`, s. Kopf-Abschnitt #2).
- [ ] OPTIONAL: eigenes `is_final_round`-Feld auf `ResultPDF` statt run_name-Heuristik — nur falls
      die Webseite es strategisch braucht; code-d1 nutzt derzeit run_name (enthaelt „Final"), reicht.
- [x] Event 18 (Halloween 30.10.) ohne AIS-Nummer = ABSICHT (Tunnellauf, nicht TKAMO-relevant) — nichts tun.

## Event-Wochenende 05./06.12.2026 (SKBS-SM + FMBB) — Prep (Stand 2026-12-01)
Details: Memory `project_skbs_fmbb_dec5_6_2026_prep` / `reference_sm_quali_import_and_meldeliste`.
- [x] SMQ-Import-Fix + Härtung (skbs_sm/is_fmbb/bccs_sm je Event-Typ, FMBB nur Kl.2/3,
      Reset nicht-zutreffender Flags) — Portal `3962d76` + Software-EXE `08C2F5F5`, deployed.
- [x] Verlinkbare Meldelisten: Portal `/events/<id>/meldeliste/sm|fmbb`, Software-Druck.
- [x] Event 37 Flags bereinigt (skbs_sm=28, is_fmbb=25, bccs_sm=0). Backup in
      `.claude/backups/event37_sm_flags_before_20261201.json`.
- [x] **SKBS-Final-Run: in der SOFTWARE angelegt (User, Sa 29.11.) — richtig & ausreichend.**
      KORREKTUR der früheren Annahme: Der Portal-Export (`build_event_export_zip`) enthält
      KEINE EventRuns und keine Funktion `_apply_eventexport_final_runs` — Runs kommen nur
      beim Resultat-Import (`runs.json` → replace, inkl. `is_final`) zurück ins Portal. Die
      SKBS-SM-Final-Berechnung läuft in der Software. Portal braucht KEINEN manuellen
      Final-Run; der Finale-Run spiegelt sich nach dem Event automatisch ins Portal.
- [x] Finale-Teilnehmerzahl per Art. 22b: bis ~15 (nicht 10 wie im Zeitplan). Konstanten!C26=15
      bereits korrekt im Zeitplan hinterlegt.
- [ ] (User) Richter auf Event 37 / im Zeitplan sind falsch — User korrigiert selbst.
- [x] **Portal-Zeitplan (`schedule_blocks`) Teilnehmerzahl Klasse-3-Läufe korrigiert**:
      `participant_count_override` Large/Kl.3 Agility+Jumping = 39 (Sa, Event 37, 28+11 FMBB-L2)
      bzw. 44 (So, Event 38, 36+8 FMBB-L2) — vorher fehlte der FMBB-„weisser Hund"-Zuschlag.
- [x] **Event-38-FMBB-Flags gesetzt** (21×, 8 Kl.2/13 Kl.3) — Sonntags-Export markiert FMBB
      über `WM EO Angemeldet` statt `S SMQ AOA`, kein Importpfad dafür (bewusst, Einzelfall).
      Backup `.claude/backups/event38_fmbb_before_20261201.tsv`.
- [x] **Portal-Zeitplan-Reihenfolge an Veranstalter-Vorgabe angepasst** (Sa: 1J,2J,1A,2A,
      Rang Kl.1+2,3A(+Belgier),3J(+Belgier),Rang Kl.3,Finale SM — So: 3J(+Belgier),3A(+Belgier),
      Open Best of Day,2A,1A,2J,1J), verifiziert über echten Seitenaufruf. Backup
      `.claude/backups/schedule_blocks_37_38_before_reorder_20261201.tsv`.
- [x] **Neuer Zeitplan-Block „Open Best of Day"** auf Event 38 angelegt (category/class=NULL,
      `participant_count_override`=70 = alle aktiven Anmeldungen).
- [x] **AgilitySoftware: „Open Best of Day"-Feature gebaut** (Portal-EventRun-Modell kann
      keinen kategorie-/klassenlosen Lauf abbilden — braucht zwingend NOT-NULL category+
      class_level; Software-Fix daher dort): neue Route „Lauf nachträglich anlegen"
      (`events_bp.add_run`) + Bulk-Hinzufügen aller Event-Teilnehmer ohne Kategorie/Klassen-
      Filter (`action=add_all` in `manage_run_participants`) + Lauf-Löschen nur wenn leer.
      Getestet (6 neue Pytest + echter EXE-Smoke-Test). **02.12. gebaut+geswappt+gestartet**
      (SHA `7C88AA14…`, inkl. ZIP-Import-Warnhinweis), live in `dist\`, Port 5000 bestätigt.
- [x] **Crash „Richter an Open Best of Day zuweisen" gefixt** (Portal `a700cf5`): gemischte
      Lauf-Blöcke ohne Kategorie/Klasse versuchten einen EventRun anzulegen (category/
      class_level dort NOT NULL) → IntegrityError. Fix: Richter landet jetzt direkt am Block
      (wie beim Finale-Block). Regressionstest + Live-Verifikation gegen den echten Block
      (621) erfolgreich, DB war durch den Crash nicht korrumpiert (sauberer Rollback).
      Deployed, Portal HTTP 200.
- [x] **Export/Import-Weg Portal↔Software getestet** (ZIP-Export Event 37+38 → Import
      geprüft): „Event-Paket importieren" (ZIP) legt immer ein neues dupliziertes Event mit
      undifferenzierten Läufen an — NICHT dafür nutzen. Richtiger Weg: „Teilnehmer
      importieren" (CSV) auf dem bestehenden Event, funktioniert korrekt. Warnhinweis auf
      `import_package.html` ergänzt. Details: `reference_zip_event_package_import_trap`.



## FMBB-Quali — Prod-Deploy (Portal LIVE seit 23.11.2026)
FMBB-Quali ist komplett gebaut+getestet (Software + Portal). Portal-Teil ist deployed.
- [x] **Portal push + deploy** inkl. **`flask db upgrade`** — DONE 23.11.2026. Commit `4757364`
      live (HEAD), Migration `sb01judge → fmbb001` gelaufen, Spalte `registrations.is_fmbb`
      (tinyint DEFAULT 0) verifiziert, Dienst RUNNING, portal.z-b.tech HTTP 200.
- [x] **AgilitySoftware push** (Commits `0e7b6be`/`81009f6`/`2e8d70c`/`7129342`/`38f8a51`) — DONE 23.11.2026.
- [x] **EXE-Rebuild/Swap** (für is_fmbb- **und** skbs_sm-Import + FMBB-/SKBS-SM-Auswertung) — DONE 23.11.2026
      (Build aus Spec `--clean`, sha `41df760a`, 83.5 MB; Smoke grün inkl. echter PDF + SKBS-Dashboard;
      Rollback `dist\AgilitySoftware_rollback_20261123.exe`).

## SKBS-SM — eigenständiger SM-Marker (LIVE seit 23.11.2026)
Separater SM-Button auf skbs_sm-Events (unabhängig von FMBB): Teilnehmer können nur SM,
nur FMBB, beides oder gar nichts laufen. Portal `b838972` (Migration skbs001), Software `a17b0d6`.
- [x] Portal push + deploy inkl. `flask db upgrade` (skbs001, Spalte `registrations.skbs_sm`) — DONE, HTTP 200.
- [x] Software: SM-Filter (`_build_skbs_sm_predicate`) + SM-only-Recompute (SCT Kl.2/3 feldabhängig) + Import.
- [x] **EXE-Rebuild** (Software importiert/filtert skbs_sm) — DONE 23.11.2026 (zusammen mit FMBB-Rebuild).
- [ ] **WICHTIG vor Ort 05.12:** Da das Portal für jede Anmeldung `skbs_sm` exportiert, ist bei
      Portal-Events der Per-Entry-Modus IMMER aktiv → **nur markierte Hunde zählen für die SM**.
      SM-Teilnehmer also zwingend markieren (SM-Button ODER `skbs_sm_config["sm_licenses"]`),
      sonst ist die SM-Rangliste leer. (Gleiche Logik wie BCCS-SM.)
- [ ] Abnahme: FMBB-Button im Dev-Portal einmal klicken (event_detail, Typ fmbb_quali/skbs_sm).
- [ ] Vor Ort 05./06.12: FMBB-Teilnehmer markieren (Portal-Button ODER Software-Bulk-Marker
      `mark_fmbb_by_licenses` mit SKBS-Lizenzliste), Dashboard/CSV gegen SKBS-Erwartung prüfen.
Details: Memory `reference_fmbb_agility_quali_reglement`.


## Titelverteidiger / Cup-System
- [x] **BCCS-Wochenende vorbei (21.–22.11.) → Konsolidierung jetzt angehbar.**
- [ ] **Generisches champion→title_defender-System bauen (Chris-Auftrag 27.11.2026:
      "Wir bauen das System dann, damit es passt. Rundum.").** HCS läuft bereits
      vollautomatisch: KO-Finalsieger landen als `CupFinalResult(final_rank=1)` im
      Cup der laufenden Saison, `cup_qualification.detect_title_defenders` liest sie beim
      Anlegen des Folgejahres-Cups automatisch aus. **BCCS/SKBS haben das NICHT** — nur
      das manuelle `EventFinalist(source='title_defender')`-Register, bisher jedes Jahr
      per Hand aus externen Vorjahresdaten befüllt (auch wenn das Event die EIGENE
      Software/Portal nutzte und der Sieger intern bekannt ist).
      **Neue Konvention (27.11., bereits im Einsatz):** `EventFinalist(source='champion')`
      = wer DIESES Event gewonnen hat (Kombi-Final `rank==1`), attached ans gewonnene
      Event, getrennt von `source='title_defender'` (= wer in ein KÜNFTIGES Event
      hineinverteidigt, Auto-Quali-relevant). Noch zu bauen: beim Anlegen eines neuen
      Jahres-Events automatisch die `champion`-Zeilen des Vorjahres-Events (gleicher Typ/
      Division) als `title_defender` ins neue Event übernehmen (Pendant zu
      `detect_title_defenders`, aber fürs EventFinalist-Register nachgebaut, da BCCS/SKBS
      kein Cup-Objekt haben). Siehe Memory `project_generic_title_defender_register`
      (Abschnitt 27.11.) für Details + bereits eingetragene 2026er-Sieger.
- [x] **2026er BCCS-Sieger nachträglich erfasst (27.11.2026):** Event 34 (SM) Hope/14848
      Intermediate + Dash/16443 Large; Event 35 (Nachwuchs) Nisha/16760 Intermediate +
      Ice/49777 Large — als `source='champion'` eingetragen (kein Deploy nötig, reine
      DB-Writes über AdminPortal-SSH, Backup
      `.claude/backups/event_finalists_34_35_before_champions_20261127.json`).
- [ ] **HCS 2027:** sobald Event/Saison kommt, läuft `seed-season-events` → legt den Cup
      `halloween_cup/season=2027` automatisch an (`_CUP_SEASON_RULESETS`). Dann schlägt das
      System die 2026er-Sieger (Carioca/Kaja/Liv/Youri) als Titelverteidiger vor;
      resultexport importiert die 2027er. Kein manueller Schritt nötig.

## Self-Service-Anmeldung testen (ENTSCHEIDUNG offen)
- [ ] Chris wollte mit dem echten „Abendmeeting" (Event 33) eine Test-Anmeldung machen,
      fand aber keinen Button. Grund: `event_view` (`/club/events/<id>/view`) ist für ECHTE
      Turniere bewusst Superadmin-only — normale Konten dürfen sich nur bei `is_test=True`
      anmelden (*„Self-Service noch im Aufbau"*). Test-Konto `test@handler.ch` (users.id 2)
      ist `club_admin` ohne Verein, NICHT Superadmin → 403, kein Button.
      Chris muss zwischen 3 Optionen wählen:
      A) Superadmin-Konto für dieses eine Event anmelden,
      B) Event 33 testweise `is_test=True` setzen (verschwindet dann aus öffentlicher Liste),
      C) Superadmin-Sperre für echte Turniere ganz entfernen (Produktentscheid, nur mit OK).

## Erledigt in Session 2026-11-19/20 (Referenz)
- MySQL-Connection-Reset-Crashes behoben (`d2c3ae9`, deployed): pool_pre_ping + pool_recycle.
- HCS-2026-Titelverteidiger im Cup-System festgesetzt (Prod Cup id 1).
- `seed-season-events` legt Saison-Cups automatisch an (`d53c6a0`, deployed).
- BCCS-2025-Titelverteidiger fürs Wochenende via agilityevents.ch-PDFs re-verifiziert (Events 34/35 korrekt).
- Manuelle Teilnehmererfassung: HF-Name per LIZ-Lookup vorausgefüllt + Verein-Datalist (`af2e6a9`, deployed).
- Teilnehmer-Dashboard: Vergangene Turniere ergänzt (`75c45a1`); „Offene Turniere" filtert jetzt
  nach Datum, nicht nur Status (`69215a3`, deployed).
- TKAMO-Autoload lief bei jedem Öffnen der Edit-Seite und überschrieb manuelle Felder → nur noch
  beim Neuanlegen automatisch (`0fdbb3a`, deployed).
- Events 34/35: Duplikat-Richter (143/144, ohne AIS, am 09.11. falsch angelegt) auf die korrekten
  Records (83 Alejandro Salas/AIS 21905, 109 Elpina Ismael/AIS 22340) umgehängt (event_runs +
  schedule_blocks-Finals + event_judges), Duplikate gelöscht. Reine Prod-Daten-Korrektur.
  Backup: `.claude/backups/events_34_35_judges_before_20261120.json`.

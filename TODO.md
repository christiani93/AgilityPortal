# AgilityPortal — Offene Punkte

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
- [ ] Finale-Teilnehmerzahl per Art. 22b: bis ~15 (nicht 10 wie im Zeitplan). Schedule-Slot prüfen.
- [ ] (User) Richter auf Event 37 / im Zeitplan sind falsch — User korrigiert selbst.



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

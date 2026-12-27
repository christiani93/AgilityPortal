---
name: mauroux_problem_multiple_handlers_same_email
description: Multiple handlers/persons registering under same email address — unclear mail routing
metadata:
  type: reference
---

## Problem

Mehrere verschiedene Handler/Personen können sich unter **der gleichen E-Mail-Adresse** anmelden:
- Person A: `christian@email.ch` + Hund "Bello" (Lizenz 12345)
- Person B: `christian@email.ch` + Hund "Mojo" (Lizenz 67890)

Beide sind unabhängige Registrations zu verschiedenen Events (oder gleichen Events mit verschiedenen Hunden).

**Risiko beim Lizenzcheck:**

1. **Klassenwechsel-Mail** kommt an → Hund "Bello" hat Klassenkonflikt
   - Mail geht an `christian@email.ch`
   - Aber welche **Person** soll bestätigen? Beide bekommen die Mail
   - **Lösung:** Mail-Text nennt **explizit Hund-Name + Lizenz**

2. **Club-Mismatch-Mail** → Welche Person betroffen?
   - Wenn nur "Bello" ein Mismatch hat, kriegt Person B eine Mail, obwohl es sie nicht betrifft
   - **Lösung:** Mail nennt **alle betroffenen Hunde** des Handlers

3. **Bestätigungs-Link** → Welche Registration wird aktualisiert?
   - Token kodiert `dog_id` + `event_id` → **eindeutig**, keine Mehrdeutigkeit
   - ✅ **Aktuell sicher**

## Aktueller Status (Session 2026-12-27)

- ✅ **Mail-Token sind eindeutig** (enthalten `dog_id`, nicht nur `email`)
- ⚠️ **Mail-Text ist klar genug?** Hund-Name + Lizenz ist present, aber nicht prominent
- ⚠️ **Doppel-Mails-Risiko:** Wenn Person B auch eine Mail mit Klassen-/Club-Mismatch hat, kriegt sie 2 separate Mails
- 🔄 **Monitoring:** Erst beobachten, wenn echte Mauroux-Situation (mehrere Handler, echtes TKAMO-Error) auftritt

## Wie es TKAMO sieht

TKAMO kennt **Lizenznummern**, nicht Handler/E-Mails. Wenn Lizenz 12345 einen Fehler hat, gibt TKAMO:
```
Falsche Klasse auf Zeile 2, Lizenz 12345. Klasse im Import: L1. Klasse im System: LA
```

Wir parsen die Zeile, finden Dog(license_no=12345), dann die erste Registration dieses Hundes → Mail an Handler.email.

**Problem:** Wenn Hund 12345 unter 2 verschiedenen Handlers angemeldet ist (beide `christian@email.ch`), kriegen **beide Handlers** die Mail, obwohl nur eine Person betroffen ist.

## Action

1. ✅ **Hund-Name + Lizenz in Mail-Text** (bereits present)
2. ⚠️ **Beobachten:** Nächster Mauroux-Fall mit echtem TKAMO-Error
3. 📋 **Falls nötig später:** De-duplicate Mails per Handler bei mehreren Hunden, oder "Alle Hunde dieses Handlers in einem Mismatch" bündeln

## Why

Mauroux ist Veranstalter mit mehreren Handlern unter gemeinsamer Mail. Beim ersten Lizenzcheck mit Fehler wird die Dynamik klar.

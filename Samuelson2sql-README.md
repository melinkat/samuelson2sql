# Samuelson2SQL - Master-Skript

Dieses Master-Skript organisiert die Ausführung verschiedener Berichts-Module für das Samuelson-System, ähnlich wie kakom2sql.py.

## Projektstruktur

\`\`\`
samuelson2sql/
├── samuelson2sql.py          # Master-Skript (dieses Skript)
├── common.py                  # Gemeinsame Funktionen
├── samuelson2sql.ini         # Konfigurationsdatei
├── warengruppenimport.py     # Warengruppen-Modul
├── frequenzbericht.py        # Frequenzbericht-Modul
├── artikelfrequenzbericht.py # Artikelfrequenzbericht-Modul
├── transaktionbericht.py     # Transaktionsbericht-Modul
├── kassiererbericht.py       # Kassiererbericht-Modul
└── artikelumsatz.py          # Artikelumsatz-Modul
\`\`\`

Alle Python-Skripte befinden sich im gleichen Ordner.

## Verwendung

### Alle Berichte ausführen (Standard)
\`\`\`bash
python samuelson2sql.py
\`\`\`

### Alle Berichte für ein bestimmtes Datum
\`\`\`bash
python samuelson2sql.py --date 2025-01-01
\`\`\`

### Einzelne Berichte ausführen
\`\`\`bash
python samuelson2sql.py --warengruppe --date 2025-01-01
python samuelson2sql.py --frequenz --artikelfrequenz
\`\`\`

### Batch-Modus (ohne Benutzerinteraktion)
\`\`\`bash
python samuelson2sql.py --batch
\`\`\`

### Verfügbare Optionen
- `--all` - Alle Berichte ausführen (Standard)
- `--warengruppe` - Warengruppenbericht
- `--frequenz` - Frequenzbericht
- `--artikelfrequenz` - Artikelfrequenzbericht
- `--transaktion` - Transaktionsbericht
- `--kassierer` - Kassiererbericht
- `--umsatz` - Artikelumsatzbericht
- `--date YYYY-MM-DD` - Datum (Standard: gestern)
- `--batch` - Batchmodus ohne Benutzerinteraktion
- `--help` - Hilfe anzeigen

## Funktionsweise

Das Master-Skript:
1. Liest die Konfiguration aus `samuelson2sql.ini`
2. Öffnet eine Datenbankverbindung
3. Erstellt eine Flag-Datei während des Imports
4. Führt die ausgewählten Berichte nacheinander aus
5. Fängt Fehler ab und protokolliert sie
6. Versendet eine E-Mail mit dem Statusbericht
7. Löscht die Flag-Datei nach Abschluss

## Konfiguration

Die Konfigurationsdatei `samuelson2sql.ini` enthält:
- Datenbankverbindungsparameter
- API-Zugangsdaten
- Pfade für Logfiles
- E-Mail-Konfiguration
- Mappings für Warengruppen und Transaktionscodes

## Externe Module

Die einzelnen Berichtsmodule bleiben extern und werden nur importiert:
- `warengruppenimport.py` - Importiert Warengruppendaten
- `frequenzbericht.py` - Erstellt Frequenzberichte
- `artikelfrequenzbericht.py` - Erstellt Artikelfrequenzberichte
- `transaktionbericht.py` - Erstellt Transaktionsberichte
- `kassiererbericht.py` - Erstellt Kassiererberichte
- `artikelumsatz.py` - Erstellt Artikelumsatzberichte

Jedes Modul kann auch eigenständig ausgeführt werden.

## Fehlerbehandlung

- Warnungen und kritische Fehler werden gezählt
- Alle Aktionen werden in Tages- und Monatsprotokollen festgehalten
- Bei Fehlern wird eine E-Mail an die konfigurierten Empfänger versendet
- Der Exit-Code zeigt den Status an (0 = OK, 1 = Fehler/Warnungen)

## Logging

- **Tagesprotokoll**: `[Tag]_tagprotokoll.log` - Wird täglich neu erstellt
- **Monatsprotokoll**: `[Monat]_protokoll.log` - Wird monatlich neu erstellt
- Alte Protokolle aus anderen Monaten/Jahren werden automatisch gelöscht

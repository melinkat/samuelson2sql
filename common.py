"""
gemeinsam benutzte Bibliotheken

Integration:
    import common
    common.deine_funktion()

Änderungen (Überarbeitung):
- Pfad-Ermittlung .py/.exe vereinheitlicht
- INI korrekt via configparser + utf-8-sig (BOM) gelesen
- GetProfile: sucht in DEFAULT + allen Sektionen, optional "SEKTION.KEY"
- INI-Caching (Reload nur bei Änderung)
- MailVersenden: robuster Empfänger-Parser
"""

from __future__ import annotations

import os
import sys
import time
import configparser
from pathlib import Path
from typing import Optional, Tuple, Dict

import pypyodbc


# ─────────────────────────────────────────────────────────────────────────────
# Globale Zustände
# ─────────────────────────────────────────────────────────────────────────────

DEBUG = False
VERSION = "1.1"

fehler_warnung = 0
fehler_kritisch = 0
logtextkomplett = ""

conn = None
cursor = None


# ─────────────────────────────────────────────────────────────────────────────
# Basisverzeichnis / INI Pfad (Script / PyInstaller)
# ─────────────────────────────────────────────────────────────────────────────

def get_base_path() -> Path:
    """Verzeichnis, in dem Script (.py) oder EXE (PyInstaller) liegt."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


BASE_PATH: Path = get_base_path()
INI_PATH: Path = BASE_PATH / "samuelson2sql.ini"


# ─────────────────────────────────────────────────────────────────────────────
# INI Cache
# ─────────────────────────────────────────────────────────────────────────────

_CONFIG: Optional[configparser.ConfigParser] = None
_CONFIG_MTIME: Optional[float] = None


def _load_config(force: bool = False) -> configparser.ConfigParser:
    """
    Lädt die INI (utf-8-sig, BOM-sicher) und cached sie.
    Reload nur wenn Datei geändert wurde oder force=True.
    """
    global _CONFIG, _CONFIG_MTIME

    cfg = configparser.ConfigParser()
    # configparser ist case-insensitive bei Keys, aber wir lassen ihn normal arbeiten
    # und suchen später robust.

    try:
        mtime = INI_PATH.stat().st_mtime
    except FileNotFoundError:
        # Keine sys.exit hier: Modul soll als Library nutzbar bleiben
        LogBuch(
            f"INI-Datei nicht gefunden: {INI_PATH}. Bitte samuelson2sql.ini neben Script/EXE legen.",
            "kritisch",
        )
        _CONFIG = cfg
        _CONFIG_MTIME = None
        return cfg

    if (not force) and _CONFIG is not None and _CONFIG_MTIME == mtime:
        return _CONFIG

    try:
        # BOM-sicher
        cfg.read(INI_PATH, encoding="utf-8-sig")
        _CONFIG = cfg
        _CONFIG_MTIME = mtime
        return cfg
    except Exception as e:
        LogBuch(f"Fehler beim Lesen der INI {INI_PATH}: {e}", "kritisch")
        _CONFIG = cfg
        _CONFIG_MTIME = mtime
        return cfg


# ─────────────────────────────────────────────────────────────────────────────
# Logging
# ─────────────────────────────────────────────────────────────────────────────

def LogBuch(logtext: str, fehler: str = "") -> None:
    """
    Schreibt Logtext in Tages- und Monatsprotokoll.
    fehler: "", "warnung", "kritisch", "debug"
    """
    global fehler_kritisch, fehler_warnung, logtextkomplett

    # Debug: nur Console, kein File
    if fehler == "debug":
        if DEBUG:
            print("  [DEBUG] " + logtext)
        return

    if fehler == "warnung":
        logtext = "    ! Warnung: " + logtext
        fehler_warnung += 1
    elif fehler == "kritisch":
        logtext = "  !!! Kritischer Fehler: " + logtext
        fehler_kritisch += 1
    else:
        logtext = "      " + logtext

    if "verarbeitet" in logtext:
        logtext = "\r\n" + logtext

    try:
        # ---------- Tageslog ----------
        taglogdateipfad = GetProfile("tagprotokoll", ".")
        taglog_dir = Path(taglogdateipfad)
        if not taglog_dir.is_absolute():
            taglog_dir = BASE_PATH / taglog_dir

        taglog_dir.mkdir(parents=True, exist_ok=True)

        tag = time.strftime("%d")
        monat = time.strftime("%m")
        taglogdatei = taglog_dir / f"{tag}_tagprotokoll.log"

        if taglogdatei.exists():
            erstellmonat = time.localtime(taglogdatei.stat().st_mtime)[1]
            if int(monat) != int(erstellmonat):
                taglogdatei.unlink(missing_ok=True)

        with taglogdatei.open("a", encoding="utf-8") as f:
            f.write(time.strftime("%H:%M:%S") + logtext + "\n")

        # ---------- Monatslog ----------
        logpfad = GetProfile("logdatei", ".")
        log_dir = Path(logpfad)
        if not log_dir.is_absolute():
            log_dir = BASE_PATH / log_dir
        log_dir.mkdir(parents=True, exist_ok=True)

        logdatei = log_dir / f"{monat}_protokoll.log"
        jahr = time.strftime("%Y")

        if logdatei.exists():
            erstelljahr = time.localtime(logdatei.stat().st_mtime)[0]
            if int(jahr) != int(erstelljahr):
                logdatei.unlink(missing_ok=True)

        with logdatei.open("a", encoding="utf-8") as f:
            f.write(logtext + "\n")

    except Exception as e:
        print("LOGGING FEHLER:", e)

    print(logtext)
    logtextkomplett += "\r\n" + logtext


# ─────────────────────────────────────────────────────────────────────────────
# INI Zugriff
# ─────────────────────────────────────────────────────────────────────────────

def GetProfile(key: str, default: str) -> str:
    """
    Liest einen Key aus samuelson2sql.ini.
    Unterstützt:
      - "Key"  → sucht in DEFAULT + allen Sektionen
      - "SEKTION.Key" → sucht gezielt in SEKTION

    Falls nicht gefunden: LogBuch(..., "kritisch") und default zurück.
    """
    cfg = _load_config()

    # 1) Sektion.Key Syntax?
    section = None
    option = key
    if "." in key:
        section, option = key.split(".", 1)
        section = section.strip()
        option = option.strip()

    # 2) gezielte Sektion
    if section:
        if cfg.has_section(section) and cfg.has_option(section, option):
            return cfg.get(section, option, fallback=default).strip()
        # auch DEFAULT prüfen
        if cfg.has_option("DEFAULT", option):
            return cfg.get("DEFAULT", option, fallback=default).strip()

        LogBuch(
            f"Schluesselwort '{key}' nicht in INI {INI_PATH} gefunden. Nehme Default {default}",
            "kritisch",
        )
        return default

    # 3) ungezielt: DEFAULT + alle Sektionen
    if cfg.has_option("DEFAULT", option):
        return cfg.get("DEFAULT", option, fallback=default).strip()

    for sec in cfg.sections():
        if cfg.has_option(sec, option):
            return cfg.get(sec, option, fallback=default).strip()

    LogBuch(
        f"Schluesselwort '{key}' nicht in INI {INI_PATH} gefunden. Nehme Default {default}",
        "kritisch",
    )
    return default


def GetProfileSection(section: str) -> dict:
    """
    Liefert alle Einträge einer INI-Sektion als Dictionary zurück.

    Beispiel:
        [ARTIKEL_ZU_WARENGRUPPE_ALT]
        101=01|Brot erm
        105=01|Brot erm

    Ergebnis:
        {
            "101": "01|Brot erm",
            "105": "01|Brot erm"
        }
    """
    cfg = _load_config()

    try:
        if not cfg.has_section(section):
            return {}

        result = {}
        for key, value in cfg.items(section):
            result[str(key).strip()] = str(value).strip()

        return result

    except Exception as e:
        LogBuch(f"GetProfileSection Fehler [{section}]: {e}", "warnung")
        return {}

# ─────────────────────────────────────────────────────────────────────────────
# DB
# ─────────────────────────────────────────────────────────────────────────────

def dboeffnen():
    """
    Öffnet SQL Server Verbindung (trusted_connection=yes).
    Setzt conn/cursor global.
    """
    global cursor, conn
    connString = (
        "Driver={SQL Server};"
        f"SERVER={GetProfile('Server','localhost\\\\sqlexpress')};"
        f"DATABASE={GetProfile('database','business')};"
        "trusted_connection=yes"
    )
    conn = pypyodbc.connect(connString)
    cursor = conn.cursor()
    return cursor


# ─────────────────────────────────────────────────────────────────────────────
# Mail
# ─────────────────────────────────────────────────────────────────────────────

def MailVersenden(betreff: str = "Testbetreff", body: str = "BodyText", is_html: bool = False) -> None:
    """
    Versendet Ergebnisse an Mailempfänger (aus INI).
    is_html = true -> Body ist html, wenn Parameter nicht angegeben ist -> dann PlainText  (False)

    Empfaenger Format (INI):
        Empfaenger=mail1@x.de,kritisch; mail2@y.de,warnung; mail3@z.de,immer

    smtp_authentifizierung:
        1 = SMTP_SSL + login
        0 = SMTP ohne login
    """
    import smtplib
    from email.utils import formatdate
    from email.mime.text import MIMEText
    from email.header import Header

    smtp_auth = GetProfile("smtp_authentifizierung", "1").strip()
    senden_from = GetProfile("Absender", "")
    senden_to = GetProfile("Empfaenger", "")
    smtp_host = GetProfile("SMTPHost", "")

    if not senden_to.strip():
        LogBuch("Keine Empfaenger in INI konfiguriert (Empfaenger=...)", "warnung")
        return

    entries = [e.strip() for e in senden_to.split(";") if e.strip()]

    for entry in entries:
        # robust: "mail,art" oder nur "mail"
        parts = [p.strip() for p in entry.split(",", 1)]
        email = parts[0]
        art = (parts[1] if len(parts) == 2 else "IMMER").upper()

        senden = False
        if "WARNUNG" in art and (fehler_warnung > 0 or fehler_kritisch > 0):
            senden = True
        if "KRITISCH" in art and fehler_kritisch > 0:
            senden = True
        if "IMMER" in art:
            senden = True

        if not senden:
            continue

        try:
            subtype = "html" if is_html else "plain"
            msg = MIMEText(body, subtype, "utf-8")
            msg["From"] = senden_from
            msg["To"] = email
            msg["Date"] = formatdate()
            msg["Subject"] = Header(betreff, "utf-8")

            smtp_user = GetProfile("SMTPLogin", "")
            smtp_pass = GetProfile("SMTPPass", "")

            if smtp_auth == "1":
                session = smtplib.SMTP_SSL(smtp_host)
                if smtp_user:
                    session.login(smtp_user, smtp_pass)
            else:
                session = smtplib.SMTP(smtp_host)

            session.sendmail(senden_from, email, msg.as_string())
            session.quit()

            LogBuch(f"Mail an {email} gesendet, weil {art}", "")

        except Exception as ex:
            LogBuch(repr(ex), "warnung")


if __name__ == "__main__":
    # Mini-Selbsttest: lädt INI und versucht Mail (wenn konfiguriert)
    MailVersenden()
#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Prüfung des Arbeitsbeginns mit der geplanten Anfangszeit aus TimeControl
Grundlage ist der aktuelle Stand von Samuelson und eine .csv aus kakom, die zu einer bestimmten Zeit (7:30) erzeugt wird.

Parameter werden aus der Datei Arbeitszeit.ini geholt. Muss im gleichen Verzeichnis der .exe liegen

Aufrufmöglichkeiten:
  ohne Parameter:  aktueller Tag
  -a  oder --arbeitstag 2026-03-20     -> arbeitstag festlegen
  -h --hilfe                           -> Hilfe

2026-03-22 V 1.1 Karenzzeit und Abrufzeit-Logik angepasst
2026-03-23 V 1.2 Karenzzeit entfernt
2026-03-23 V 1.3 modul common benutzt / samuelson2sql.ini als ini-Datei
2026-03-27 V 1.4 KI-Abfrage eingefügt (Google Gemini)
"""

from __future__ import annotations
from datetime import datetime
from typing import Any, Dict, List, Tuple, Optional
import csv
import requests
import urllib3
import pypyodbc
import configparser
import os
import sys
import common

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

VERSION="1.4"
DEBUG_MODE = False    #common.GetProfile("ArbeitsbeginnDebug", "1") not in ("0", "false", "False", "")

RED = "\033[31m"        # für Status
RESET = "\033[0m"

def debug(msg: str) -> None:
    if DEBUG_MODE:
        print(msg)


def _norm(v: Any) -> str:
    return str(v).strip() if v is not None else ""


def _norm_persnr(v: Any) -> str:
    return _norm(v).lstrip("0")


def _to_local_naive(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt
    return dt.replace(tzinfo=None)


def fetch_api_data(endpoint: str, filter_query: str = "") -> List[Dict[str, Any]]:
    BASE_URL = common.GetProfile("BASE_URL", "https://example/api/samuelson/posdata/v1.0/companies(XXXXX)")
    USERNAME = common.GetProfile("USERNAME", "")
    PASSWORD = common.GetProfile("PASSWORD", "")
    
    url = f"{BASE_URL}/{endpoint}"
    if filter_query:
        url += f"?$filter={filter_query}"
    
    try:
        r = requests.get(url, auth=(USERNAME, PASSWORD), verify=False, timeout=60)
        r.raise_for_status()
        return r.json().get("value", [])
    except Exception as e:
        print(f"API Fehler {endpoint}: {e}", "kritisch")
        return []

    
# --- KI-Abfrage  -----
from google import genai
def ki_abfrage(html_tabelle):
    MY_API_KEY = "AIzaSyAlNPBIgUQp-TPjKOHpRyUEzo1c4MlxZzE"
    client = genai.Client(api_key=MY_API_KEY)
    prompt = common.GetProfile("KI_PROMPTS.filial_analyse", "Mache nichts") + html_tabelle
    
    promptx = f"""
        Du bist ein Analyse-Bot für Dienstpläne. Analysiere die folgende HTML-Tabelle.
        
        ### ZIEL:
        Erstelle eine kurze, sachliche Zusammenfassung für eine E-Mail an den Leiter. Ohne Anrede.
        
        ### REGELN FÜR DIE ANTWORT:
        1. Nutze AUSSCHLIESSLICH HTML-Tags für die Formatierung.
        2. Nutze <p> für Absätze, <ul> und <li> für Listen, <strong> für Fettdruck.
        3. Verwende NIEMALS Markdown (keine *, keine #, keine **).
        4. Antworte direkt mit dem HTML-Inhalt, ohne ```html umschließende Tags.
        5. Wenn kritische Fehler vorliegen (unbesetzt), schreibe den Text in rot: <span style="color:red;">...</span>.
    
        ### ANALYSE-FOKUS:
        - Welche Filiale ist unbesetzt? (Ignoriere 'Offene Buchungen').
        - 'Offene Buchungen' nicht beachten!
        - Besondere Auffälligkeiten (z.B. Verspätungen).
        - Ignoriere Verspätungen von weniger als 5 Minuten.
    
        ### DATEN:
        {html_tabelle}
        """
        
    try:
        response = client.models.generate_content(
            model="gemini-2.5-flash",
            contents=prompt
        )
        
        # Bereinigung: Falls die KI doch Code-Zäune nutzt
        clean_html = response.text.replace("```html", "").replace("```", "").strip()
        
        # Optional: Ein Trenner-Element hinzufügen
        return f"<div style='font-family:sans-serif; border-bottom:2px solid #eee; padding-bottom:20px; margin-bottom:20px;'>{clean_html}</div>"
    
    except Exception as e:
        return f"<p>Fehler bei der KI-Analyse: {e}</p>"
   
   
    '''
    try:
        response = client.models.generate_content(
           # model="gemini-3.1-flash-lite-preview", 
            model="gemini-2.5-flash",
            contents=ki_anfrage
        )
        
        print("--- Antwort von Gemini 3.1 ---")
        print(response.text)
        return response.text
    
    except Exception as e:
        print(f"Fehler: {e}")   
        return ""
    '''
    
    
def parse_dt(e: Dict[str, Any]) -> Optional[datetime]:
    ts = e.get("eventdatetimelocal") or e.get("eventdatetimeutc")
    if not ts:
        return None
    try:
        return _to_local_naive(datetime.fromisoformat(str(ts).replace("Z", "+00:00")))
    except Exception:
        return None


def get_db_connection():
    connString = (
        "Driver={SQL Server};"
        "SERVER=" + common.GetProfile("Server", "localhost\\sqlexpress") + ";"
        "DATABASE=" + common.GetProfile("DatabaseArbeitszeit", "business") + ";"
        "trusted_connection=yes"
    )
    return pypyodbc.connect(connString)


def mail_versenden(betreff: str, body: str) -> None:
    import smtplib
    from email.utils import formatdate
    from email.mime.text import MIMEText
    from email.header import Header

    # Alle Parameter aus der Arbeitszeit.ini via lokaler GetProfile Funktion
    smtp_host = common.GetProfile("smtphost", "smtp.strato.de")
    smtp_port = int(common.GetProfile("SMTP_PORT", "587"))
    smtp_user = common.GetProfile("Absender", "")
    smtp_pass = common.GetProfile("SMTPPass", "")
    smtp_auth = common.GetProfile("smtp_authentifizierung", "1").strip()
    smtp_login = common.GetProfile("SMTPLogin","")
    
    # Empfänger aus der INI (REPORT_EMPFAENGER laut Ihrer Datei)
    senden_to = common.GetProfile("MailEmpfaengerArbeitsbeginn", "") 
    senden_from = smtp_user

    if not senden_to:
        print("Fehler: Kein Empfänger in der INI gefunden.")
        return

    try:
        # Prüfen, ob der übergebene Body bereits HTML-Tags enthält
        is_already_html = "<table>" in body.lower() or "<html>" in body.lower()
    
        if is_already_html:
            # Falls es schon HTML ist, nehmen wir es 1:1
            html_content = body
        else:
            # Nur wenn es REINER TEXT ist, wenden wir das Courier-Styling
            # und die <br>-Konvertierung an
            html_content = f"""
                    <html>
                    <head>
                    <style>
                      body {{ font-family: 'Courier New', Courier, monospace; font-size: 13px; white-space: pre;}}
                    </style>
                    </head>
                    <body>{body.replace(chr(10), '<br>')}</body>
                    </html>
                    """
    
        msg = MIMEText(html_content, "html", "utf-8")
        msg["From"] = senden_from
        msg["To"] = senden_to
        msg["Date"] = formatdate()
        msg["Subject"] = Header(betreff, "utf-8")
    
        # ... Rest der SMTP-Logik (Verbindung, STARTTLS, Login) bleibt gleich ...

        # Verbindung & Authentifizierung
        if smtp_auth == "1":
            session = smtplib.SMTP(smtp_host, smtp_port, timeout=20)
            session.starttls() # Für Port 587 erforderlich
            if smtp_user:
                session.login(smtp_login, smtp_pass)
        else:
            session = smtplib.SMTP(smtp_host, smtp_port, timeout=20)

        session.send_message(msg)
        session.quit()
        print(f"Bericht erfolgreich an {senden_to} gesendet.")

    except Exception as e:
        print(f"Fehler beim Mailversand: {e}")
        
        
def fetch_person_name(
    personid: str,
    actions: List[Dict[str, Any]],
    cache: Dict[str, str] | None = None,
) -> str:
    pid = _norm_persnr(personid)
    if not pid:
        return ""

    if cache is not None and pid in cache:
        return cache[pid]

    for action in actions or []:
        if _norm_persnr(action.get("personid", "")) == pid:
            if action.get("del", False) is True:
                return ""
            for field in [
                "personname", "employeename", "name", "fullname",
                "displayname", "firstname", "lastname"
            ]:
                name = _norm(action.get(field, ""))
                if name:
                    if cache is not None:
                        cache[pid] = name
                    return name
            break

    name = ""
    try:
        person_data = fetch_api_data("person", f"personid eq '{pid}' and del eq false")
        if not person_data and pid.isdigit():
            person_data = fetch_api_data("person", f"personid eq {pid} and del eq false")

        if person_data:
            for field in ["firstname", "lastname", "name", "fullname", "displayname", "personname"]:
                name = _norm(person_data[0].get(field, ""))
                if name:
                    break
    except Exception as e:
        print(f"Fehler beim Holen des Personennamens für {pid}: {e}", "warnung")
        # common.LogBuch(f"Fehler beim Holen des Personennamens für {pid}: {e}", "warnung")

    if cache is not None:
        cache[pid] = name
    return name


def get_csv_path() -> str:
    csv_pfad = _norm(common.GetProfile("CsvQuellPfad", "")).strip('"\'')
    candidates = [
        csv_pfad,
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "ArbBeginn.csv"),
        "ArbBeginn.csv",
    ]
    for path in candidates:
        if path and os.path.isfile(path):
            return path
    return candidates[0] or candidates[1] or os.path.join(os.path.dirname(os.path.abspath(__file__)), "ArbBeginn.csv")


def parse_csv_booking_dt(datum_str: str, buchzeit_str: str) -> Optional[datetime]:
    datum = _norm(datum_str)
    buchzeit = _norm(buchzeit_str)
    if not datum or not buchzeit:
        return None

    # Altes Format aus ArbBeginn.py: '+HHMM'
    if len(buchzeit) >= 5 and buchzeit[0] in "+-":
        hh = buchzeit[1:3]
        mm = buchzeit[3:5]
    else:
        digits = "".join(ch for ch in buchzeit if ch.isdigit())
        if len(digits) < 4:
            return None
        hh = digits[-4:-2]
        mm = digits[-2:]

    try:
        return datetime.strptime(f"{datum}{hh}{mm}", "%d%m%Y%H%M")
    except Exception:
        return None


def load_csv_logins(arbeitstag_dt: datetime) -> Tuple[Dict, Dict, Dict, Dict]:
    csv_path = get_csv_path()
    earliest = {}
    all_logins = {}
    csv_names = {}
    csv_em_times = {}

    if not os.path.isfile(csv_path):
        print(f"{RED}WARNUNG: CSV-Datei nicht gefunden unter: {csv_path}{RESET}")
        return earliest, all_logins, csv_names, csv_em_times

    target_date = arbeitstag_dt.strftime("%d%m%Y")
    csv_has_valid_date = False

    # ... (vorheriger Code bleibt gleich)
    with open(csv_path, "r", newline="", encoding="utf-8-sig") as csvdatei:
        reader = csv.reader(csvdatei, delimiter=";")
        for row in reader:
            if not row or len(row) < 10:
                continue

            filiale = _norm(row[1])
            empf_datum = _norm(row[3])
            em_zeit_raw = _norm(row[4])
            persnr_csv = _norm_persnr(row[5])
            buchzeit = _norm(row[6])
            name = _norm(row[9])

            key = make_key(filiale, persnr_csv)
            
            # Namen immer cachen, egal welches Datum in der Zeile steht
            if name:
                csv_names[key] = name

            # NUR wenn das Datum stimmt, die Buchungszeiten verarbeiten
            if empf_datum == target_date:
                login_dt = parse_csv_booking_dt(empf_datum, buchzeit)
                em_dt = parse_csv_booking_dt(empf_datum, em_zeit_raw)

                all_logins.setdefault(key, []).append(login_dt)

                if em_dt:
                    csv_em_times[key] = em_dt

                if key not in earliest or (login_dt and login_dt < earliest[key]):
                    earliest[key] = login_dt

    return earliest, all_logins, csv_names, csv_em_times

def GetTcPlanDaten(datum_str: str) -> Dict[Tuple[str, str], Dict[str, Any]]:
    """
    datum_str = DDMMYYYY
    Vergleich erfolgt filialscharf über (Filiale, PersNr).
    Relevante geplante Anmeldezeit ist RealIn.
    Datum/Uhrzeit dienen nur der Protokollierung.
    """
    sql_datum = datetime.strptime(datum_str, "%d%m%Y").date()

    conn = get_db_connection()
    cur = conn.cursor()
    sql = """
        SELECT
            LTRIM(RTRIM(Mitarbeiternummer)) AS Mitarbeiternummer,
            LTRIM(RTRIM(Kostenstelle)) AS Kostenstelle,
            Datum,
            Uhrzeit,
            RealIn,
            Zuordnungsdatum
        FROM TC_Hatscher.tc.Zeitkontenbuchungen
        WHERE Zeitkontonummer = 1
          AND CAST(RealIn AS date) = ?
          AND Kostenstelle NOT IN ('94', '100', '150', '800')
    """
    cur.execute(sql, (sql_datum,))

    plan: Dict[Tuple[str, str], Dict[str, Any]] = {}
    rows = cur.fetchall()
    debug(f"[DEBUG][TC] Lade TC-Daten für {sql_datum} - Zeilen: {len(rows)}")

    for row in rows:
        persnr = _norm_persnr(row[0])
        filiale = _norm(row[1])
        datum = row[2]
        uhrzeit = row[3]
        realin = row[4]
        zuordnungsdatum = row[5]
        key = make_key(filiale, persnr)

        soll = _to_local_naive(realin) if isinstance(realin, datetime) else None

        debug(
            f"[DEBUG][TC][ROW] key={key} Datum={datum} Uhrzeit={uhrzeit} "
            f"RealIn={realin} Zuordnung={zuordnungsdatum} Soll={soll} "
            f"TypSoll={type(soll).__name__ if soll is not None else 'None'}"
        )

        if key in plan:
            debug(
                f"[DEBUG][TC][DUPLIKAT] key={key} "
                f"alt_soll={plan[key]['soll']} neu_soll={soll}"
            )

        plan[key] = {
            "filiale": filiale,
            "persnr": persnr,
            "soll": soll,
            "realin": realin,
            "datum": datum,
            "uhrzeit": uhrzeit,
            "zuordnungsdatum": zuordnungsdatum,
        }

    conn.close()
    debug(f"[DEBUG][TC] Ergebnis-Keys: {len(plan)}")
    return plan


def dt_to_hhmm(dt: Optional[datetime]) -> str:
    """Konvertiert datetime in das Format HH:MM"""
    if not dt:
        return ""
    return dt.strftime("%H:%M")


def dt_to_decimal_hours(dt: Optional[datetime]) -> str:
    # wird nicht mehr benutzt
    if not dt:
        return ""
    value = dt.hour + (dt.minute / 60.0)
    return f"{value:.2f}".replace(".", ",")


def decimal_str_from_minutes(minutes: Optional[int]) -> str:
    if minutes is None:
        return ""
    value = minutes / 60.0
    return f"{value:.2f}".replace(".", ",")


def datetime_to_minutes(dt: Optional[datetime]) -> Optional[int]:
    if dt is None:
        return None
    return dt.hour * 60 + dt.minute

def make_key(filiale, persnr):
    return (_norm(filiale).lstrip("0"), _norm_persnr(persnr))

def calc_status(
    login_dt: Optional[datetime],
    tc_dt: Optional[datetime],
    abruf_dt: datetime,  # Abrufzeit statt aktueller Zeit
) -> Tuple[str, str, str]:
    login_min = datetime_to_minutes(login_dt)
    tc_min = datetime_to_minutes(tc_dt)

    # Sonderfall: Login ohne Plan
    if tc_min is None and login_min is not None:
        return " Ungeplant", "", ""

    # Sonderfall: Nichts vorhanden
    if tc_min is None and login_min is None:
        return "", "", ""

    tc_text = format_minutes_to_hhmm(tc_min)

    # Fall: Noch keine Buchung vorhanden
    if login_min is None:
        # Verwende Abrufzeit statt aktueller Zeit
        abruf_min = abruf_dt.hour * 60 + abruf_dt.minute
        if abruf_min >= tc_min:
            return " Offen", tc_text, tc_text
        return " Ausstehend", tc_text, tc_text

    # Differenz berechnen (Soll - Ist)
    diff_min = tc_min - login_min
    
    # Status als HH:MM mit Vorzeichen
    status_text = format_minutes_to_hhmm(diff_min, show_sign=True)
    
    return status_text, tc_text, tc_text


def format_minutes_to_hhmm(minutes: Optional[int], show_sign: bool = False) -> str:
    """Konvertiert Minuten in HH:MM. Optional mit Vorzeichen (+/-)."""
    if minutes is None:
        return ""
    
    sign = ""
    if show_sign:
        sign = " " if minutes >= 0 else "-"     # leerzeichen für +
    
    abs_mins = abs(minutes)
    hh = abs_mins // 60
    mm = abs_mins % 60
    return f"{sign}{hh:02d}:{mm:02d}"



def merge_earliest_logins(
    api_earliest: Dict[Tuple[str, str], datetime],
    api_all: Dict[Tuple[str, str], List[datetime]],
    csv_earliest: Dict[Tuple[str, str], datetime],
    csv_all: Dict[Tuple[str, str], List[datetime]],
) -> Tuple[Dict[Tuple[str, str], datetime], Dict[Tuple[str, str], List[datetime]], Dict[Tuple[str, str], str]]:
    merged_all: Dict[Tuple[str, str], List[datetime]] = {}
    merged_earliest: Dict[Tuple[str, str], datetime] = {}
    source_map: Dict[Tuple[str, str], str] = {}

    for key in set(api_all.keys()) | set(csv_all.keys()):
        merged_all[key] = []
        if key in api_all:
            merged_all[key].extend(api_all[key])
        if key in csv_all:
            merged_all[key].extend(csv_all[key])

    for key, values in merged_all.items():
        if not values:
            continue
        first_login = min(values)
        merged_earliest[key] = first_login

        api_first = api_earliest.get(key)
        csv_first = csv_earliest.get(key)
        if api_first and csv_first:
            if api_first <= csv_first:
                source_map[key] = "API"
            else:
                source_map[key] = "CSV"
        elif api_first:
            source_map[key] = "API"
        elif csv_first:
            source_map[key] = "CSV"
        else:
            source_map[key] = ""

        debug(f"[DEBUG][LOGIN][MERGED] key={key} first_login={first_login} quelle={source_map[key]} all={merged_all[key]}")

    return merged_earliest, merged_all, source_map


def run_check(arbeitstag) -> int:
    if isinstance(arbeitstag, str):
        arbeitstag_dt = datetime.strptime(arbeitstag, "%Y-%m-%d")
    else:
        arbeitstag_dt = arbeitstag
    script_start_zeit = datetime.now()

    businessday = arbeitstag_dt.strftime("%Y-%m-%d")
    datum_ddmmyyyy = arbeitstag_dt.strftime("%d%m%Y")
    anzeige_datum = arbeitstag_dt.strftime("%d.%m.%Y")
    
    now = datetime.now()
    if arbeitstag_dt.date() < now.date():
        now = arbeitstag_dt.replace(hour=23, minute=59)

    actions = fetch_api_data("personaction", f"businessday eq {businessday}")
    api_earliest_login, api_all_logins = {}, {} # Vereinfacht für Darstellung

    for e in actions:
        if _norm(e.get("persontype", "")).upper() != "EMPL": continue
        if _norm(e.get("eventtype", "")).upper() != "LOGIN": continue
        store_id, person_id = _norm(e.get("chainstoreid", "")), _norm_persnr(e.get("personid", ""))
        login_ts = parse_dt(e)
        if login_ts:
            key = make_key(store_id, person_id)
            api_all_logins.setdefault(key, []).append(login_ts)
            if key not in api_earliest_login or login_ts < api_earliest_login[key]:
                api_earliest_login[key] = login_ts

    csv_earliest_login, csv_all_logins, csv_names, csv_em_times = load_csv_logins(arbeitstag_dt)
    earliest_login, all_logins, source_map = merge_earliest_logins(api_earliest_login, api_all_logins, csv_earliest_login, csv_all_logins)
    tc_plan = GetTcPlanDaten(datum_ddmmyyyy)
    all_keys = set(earliest_login.keys()) | set(tc_plan.keys())
    csv_warnung = ""
    if not csv_earliest_login and not csv_names:
        csv_warnung = "<p style='color:red; font-weight:bold;'>WARNUNG: Keine CSV-Daten geladen (Datei fehlt oder Datum falsch)!</p>"    

    # --- HTML & Mail Vorbereitung ---
    html_body = f"""
    <html>
    <head>
        <style>
            table {{ border-collapse: collapse; font-family: sans-serif; width: 100%; }}
            th, td {{ border: 1px solid #ddd; padding: 8px; text-align: left; }}
            th {{ background-color: #f2f2f2; }}
            .late {{ color: red; font-weight: bold; }}
            .store-row {{ background-color: #e9ecef; font-weight: bold; }}
            .offen {{ color: #FFA500; font-weight: bold; }}  /* Orange/Gelb für "Offen" Status */
        </style>
    </head>
    <body>
        <h2>Arbeitsbeginn der Mitarbeiter für den {anzeige_datum} Version {VERSION}</h2>{csv_warnung}
    """

    print(f"\nPRÜFUNG FÜR DEN {anzeige_datum}\n" + "-"*60)
    
    last_store = None
    name_cache = {}
    
    table_content = "<table><tr><th>PersNr</th><th>Name</th><th>Buchung</th><th>TC-Soll</th><th>Abruf</th><th>Status</th></tr>"

    for store, persnr in sorted(all_keys, key=lambda x: (int(x[0]), int(x[1]))): 
        if store != last_store:
            print(f"\nFILIALE: {store}")
            table_content += f"<tr class='store-row'><td colspan='6'>FILIALE: {store}</td></tr>"
            last_store = store        

        login_dt = earliest_login.get((store, persnr))
        tc_rec = tc_plan.get((store, persnr))
        tc_dt = tc_rec["soll"] if tc_rec else None
        csv_em_dt = csv_em_times.get((store, persnr))
        
        csv_em_dt = csv_em_times.get((store, persnr))
        
        # CSV nur verwenden wenn vorhanden, sonst API-Zeit
        if csv_em_dt:
            display_em_dt = csv_em_dt
        else:
            display_em_dt = script_start_zeit        
        # --- Zeilen ausblenden, wenn TC-Soll größer als Abrufzeit ist---
        if common.GetProfile("AbrufzeitKleinerTC-Soll", "").lower() == "anzeigen" and tc_dt and display_em_dt:
            tc_min = tc_dt.hour * 60 + tc_dt.minute
            abruf_min = display_em_dt.hour * 60 + display_em_dt.minute
            
            # Wenn TC-Soll später als die Abrufzeit ist -> Zeile überspringen
            if tc_min > abruf_min:
                # Nur überspringen, wenn CSV valide ist
                if csv_em_dt:
                    continue
                
        name = fetch_person_name(persnr, actions, name_cache) or csv_names.get((store, _norm_persnr(persnr)), f"ID:{persnr}")
        buzeit = dt_to_hhmm(login_dt)
        emzeit = dt_to_hhmm(display_em_dt)
        status, tc_text, em_limit = calc_status(login_dt, tc_dt, display_em_dt)

        # Konsolen-Print
        print(f"{persnr.zfill(6):<6} {name[:25]:<25} {buzeit:<6} {tc_text:<6} {emzeit:<6} {status:<8}")

        # HTML-Zeile (Farbe bei Verspätung und "Offen")
        status_class = ""
        if status.startswith("-"):
            status_class = "class='late'"
        elif status.strip() == "Offen":
            status_class = "class='offen'"
        
        table_content += f"""
        <tr>
            <td>{persnr}</td><td>{name}</td><td>{buzeit}</td><td>{tc_text}</td>
            <td>{emzeit}</td><td {status_class}>{status}</td>
        </tr>"""

    html_body += table_content + "</table></body></html>"
    
    if common.GetProfile("KI-Abfrage", "ja").lower() == "ja":
        print(".. denke nach.... KI-Abfrage")
        ki_ergebnis = ki_abfrage(html_body)
        html_body = ki_ergebnis + html_body

    # --- Versand ---
    mail_to = common.GetProfile("MailEmpfaengerArbeitsbeginn", "admin@example.com")
    subject = f"Arbeitsbeginn Bericht {anzeige_datum}"
    
    try:
        # Falls common.SendMail HTML unterstützt:
        # common.SendMail(mail_to, subject, html_body)
        html_versenden = True
        mail_versenden(subject, html_body)
        print("\nE-Mail erfolgreich versendet.")
    except Exception as e:
        print(f"\nFehler beim Mail-Versand: {e}")

    print(f"Arbeitsbeginn-Prüfung abgeschlossen: {businessday}", "info")
    common.LogBuch(f"Arbeitsbeginn-Prüfung abgeschlossen: {businessday}", "info")
    return 0


import argparse
import sys
import time
from datetime import datetime


if __name__ == "__main__":
    # add_help=False falls du -h komplett selbst definieren willst, 
    # aber der Standard ist meist besser:
    parser = argparse.ArgumentParser(
        description="Programm zur Prüfung von Arbeitstagen.",
        add_help=True # Erzeugt automatisch -h und --help
    )
    
    # Parameter definieren
    parser.add_argument(
        "-a", "--arbeitstag", 
        help="Das Datum im Format YYYY-MM-DD. Wenn fehlt: Heute.",
        type=str,
        default=None
    )

    try:
        # Wenn der User -h eingibt, gibt das Programm die Hilfe aus und beendet sich sofort.
        args = parser.parse_args()

        # Logik für den Standardwert (Heute)
        if args.arbeitstag:
            arbeitstag = args.arbeitstag
        else:
            arbeitstag = datetime.now().strftime("%Y-%m-%d")
        arbeitstag = "2026-03-12"
        rc = run_check(arbeitstag)

    except Exception as e:
        msg = f"Konfig/Runtime Fehler: {e}"
        print(msg)
        rc = 3
    
    time.sleep(10)
    sys.exit(rc)
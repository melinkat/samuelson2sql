#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""arbeitszeit.py

Arbeitszeit aus dem Journal (personaction) ableiten.

Warum:
- Die komplette Arbeitszeit wird nicht als eigener OData-Endpoint bereitgestellt.
- Daher werden AN-/ABMELDUNGEN (LOGIN/LOGOUT) aus personaction gepaart.

Zieltabelle: ArbZ20KakomQuelle

Struktur (Vorgabe):
  Datum             varchar(8)   NOT NULL   ttmmyyyy
  Kassennummer      varchar(6)   NOT NULL   letzte 2 Stellen Filialnummer + Kassennummer 2-stellig  !!
  Mitarbeiternummer varchar(6)   NOT NULL   6-stellig
  Von               varchar(5)   NOT NULL   aus 06:45 -> +0645
  Bis               varchar(5)   NOT NULL   aus 18:30 -> +1830
  Nettoarbeitszeit  varchar(7)   NULL       +HHMM00 (z.B. +064400)
  Mitarbeitername   varchar(32)  NULL
  Uhrzeit           varchar(4)   NOT NULL   Abrufzeit HHMM (z.B. 0230)

Primärschlüssel: Datum, Kassennummer, Mitarbeiternummer, Von, Bis
- Wenn ein Eintrag mit gleichem PK existiert, wird er vor dem Insert gelöscht.

Businessday:
- Standard: gestern
- Optional als Parameter:
    Standard        python arbeitszeit.py                    Ohne Argument wird automatisch nur gestern verarbeitet.
    Einzelner Tag   python arbeitszeit.py 2026-02-20        Verarbeitet exakt diesen einen Tag.
    Zeitraum        python arbeitszeit.py ab2026-02-01      Verarbeitet alle Tage vom 01.02.2026 bis gestern.
    Alternative Formate  python arbeitszeit.py 20022026     Akzeptiert auch YYYYMMDD oder DDMMYYYY.

Return-Codes:
  0 = OK
  3 = Konfig-/INI-Fehler oder DB/API-Fehler
  
  2026-03-26  V 1.4  Vor Eintrag wird wird der alte Datensatz (Datum, Mitarbeiternummer, Filiale) gelöscht. Kasse wird nicht beachtet.
"""

from __future__ import annotations
import sys
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple
from collections import defaultdict
import requests
import urllib3
import pypyodbc
import argparse
import common

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

VERSION = "1.4"
DEBUG = False

BASE_URL = common.GetProfile("BASE_URL", "https://example/api/samuelson/posdata/v1.0/companies(XXXXX)",)
USERNAME = common.GetProfile("USERNAME", "")
PASSWORD = common.GetProfile("PASSWORD", "")

def debug(msg):
    if DEBUG == True:
        print(msg)
        
        
def _norm(v: Any) -> str:
    return str(v).strip() if v is not None else ""


def fetch_api_data(endpoint: str, filter_query: str = "") -> List[Dict[str, Any]]:
    url = f"{BASE_URL}/{endpoint}"
    if filter_query:
        url += f"?$filter={filter_query}"
    try:
        r = requests.get(url, auth=(USERNAME, PASSWORD), verify=False, timeout=60)
        r.raise_for_status()
        return r.json().get("value", [])
    except Exception as e:
        common.LogBuch(f"API Fehler {endpoint}: {e}", "kritisch")
        return []


def parse_dt(e: Dict[str, Any]) -> Optional[datetime]:
    ts = e.get("eventdatetimelocal") or e.get("eventdatetimeutc")
    if not ts:
        return None
    try:
        return datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    except Exception:
        return None


def build_store_filter(businessday: str, filialen: List[str]) -> str:
    ors = " or ".join([f"chainstoreid eq '{f}'" for f in filialen])
    return f"(businessday eq {businessday}) and ({ors})"


def get_all_stores(businessday: str) -> List[str]:
    """Lädt alle verfügbaren Filialen für den aktuellen Tag aus der API."""
    try:
        actions = fetch_api_data("personaction", f"businessday eq {businessday}")
        stores = set()
        for action in actions:
            store = _norm(action.get("chainstoreid", ""))
            if store:
                stores.add(store)
        return sorted(list(stores))
    except Exception as e:
        common.LogBuch(f"Fehler beim Laden der Filialen: {e}", "kritisch")
        return []


def fetch_person_name(
    personid: str,
    actions: List[Dict[str, Any]],
    cache: Optional[Dict[str, str]] = None,
    ) -> str:
    """Name über personaction-Fallback + person-Collection via $filter."""
    pid = _norm(personid)
    if not pid:
        return ""

    if cache is not None and pid in cache:
        return cache[pid]

    # 1) Fallback in personaction
    for action in actions or []:
        if _norm(action.get("personid", "")) == pid:
            if action.get("del", False) is True:
                return ""
            for field in [
                "personname",
                "employeename",
                "name",
                "fullname",
                "displayname",
                "firstname",
                "lastname",
            ]:
                name = _norm(action.get(field, ""))
                if name:
                    if cache is not None:
                        cache[pid] = name
                    return name
            break

    # 2) person-API per Filter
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
        common.LogBuch(f"Fehler beim Holen des Personennamens für {pid}: {e}", "warnung")

    if cache is not None:
        cache[pid] = name
    return name


def _parse_businessdays_from_args() -> List[str]:
    """Extrahiert Datumsliste aus sys.argv. Unterstützt 'abYYYY-MM-DD'."""
    yesterday = datetime.now() - timedelta(days=1)

    if len(sys.argv) < 2 or not sys.argv[1].strip():
        return [yesterday.strftime("%Y-%m-%d")]

    arg = sys.argv[1].strip().lower()
    is_range = arg.startswith("ab")
    date_str = arg[2:] if is_range else arg

    start_dt = None
    for fmt in ("%Y-%m-%d", "%Y%m%d", "%d%m%Y"):
        try:
            start_dt = datetime.strptime(date_str, fmt)
            break
        except ValueError:
            continue

    if not start_dt:
        raise ValueError("Format: [ab]YYYY-MM-DD | [ab]YYYYMMDD | [ab]DDMMYYYY")

    if is_range:
        days = []
        while start_dt <= yesterday:
            days.append(start_dt.strftime("%Y-%m-%d"))
            start_dt += timedelta(days=1)
        return days

    return [start_dt.strftime("%Y-%m-%d")]


def _parse_time_hhmm(dt: datetime) -> str:
    """Aus datetime -> +HHMM."""
    return f"+{dt.strftime('%H%M')}"


def _format_netto(start: datetime, end: datetime) -> str:
    """
    Die erfassten Sekunden werden kaufmännisch gerundet.
    Bei 30 Sekunden wird aufgerundet.
    """
    if end <= start:
        return ""

    total_seconds = (end - start).total_seconds()
    total_minutes = int(round(total_seconds / 60))

    hh = total_minutes // 60
    mm = total_minutes % 60

    if hh > 99:
        hh = 99

    return f"+{hh:02d}{mm:02d}00"


def _build_kassennummer(chainstoreid: str, kasse_raw: Any) -> str:
    """
    Kassennummer:
    - nur 01 oder 02 zulässig
    - niemals 00 oder 0
    - sonst Datensatz ignorieren (return "")
    """
    fil = _norm(chainstoreid)
    if not fil:
        return ""

    last2 = fil[-2:] if len(fil) >= 2 else fil.zfill(2)

    k = _norm(kasse_raw)
    digits = "".join(ch for ch in k if ch.isdigit())

    if not digits:
        return ""

    try:
        k_int = int(digits)
    except ValueError:
        return ""

    if k_int not in (1, 2):
        return ""

    k2 = f"{k_int:02d}"
    return f"{last2}{k2}"


def _extract_till(e: Dict[str, Any]) -> Any:
    for k in [
        "cashboxid",
        "tillid",
        "till",
        "posid",
        "pos",
        "register",
        "registernumber",
        "cashregister",
        "kassennummer",
        "kasse",
    ]:
        if k in e and e.get(k) is not None:
            print(e.get(k))
            return e.get(k)
    return None


#  Falls nur nach Filiale gesucht werden soll


def pair_logins_logouts(actions):
    # GRUPPIERUNG: Nur nach Store und Person (Kasse wird ignoriert für das Pairing)
    grouped_events = defaultdict(list)
    for act in actions:
        key = (act['chainstoreid'], act['personid'])
        grouped_events[key].append(act)

    segments = []

    for key, events in grouped_events.items():
        store_id, person_id = key
        
        # WICHTIG: Alle Events dieses Mitarbeiters im Store zeitlich sortieren
        events.sort(key=lambda x: x['eventdatetimelocal'])
        
        current_login_dt = None
        current_cashbox = None
        
        for ev in events:
            etype = ev['eventtype']
            # Zeitstempel parsen
            dt = datetime.fromisoformat(ev['eventdatetimelocal'].replace('Z', '+00:00'))
            
            if etype == 'LOGIN':
                # Wir merken uns die Kasse, an der eingeloggt wurde
                current_login_dt = dt
                current_cashbox = ev['cashboxid']
            
            elif etype == 'LOGOUT':
                if current_login_dt:
                    # ERFOLG: Wir paaren das letzte LOGIN mit diesem LOGOUT,
                    # egal ob die cashboxid identisch ist!
                    segments.append({
                        "chainstoreid": store_id,
                        "kassennummer": current_cashbox, # Start-Kasse
                        "personid": person_id,
                        "start_dt": current_login_dt,
                        "end_dt": dt,
                        "exit_kasse": ev['cashboxid'] # Optional: Ende-Kasse merken
                    })
                    current_login_dt = None
                else:
                    # Sonderfall: Logout ohne vorherigen Login im Datensatz
                    segments.append({
                        "chainstoreid": store_id,
                        "kassennummer": ev['cashboxid'],
                        "personid": person_id,
                        "start_dt": dt,
                        "end_dt": dt
                    })

        # Offene Logins am Ende
        if current_login_dt:
            segments.append({
                "chainstoreid": store_id,
                "kassennummer": current_cashbox,
                "personid": person_id,
                "start_dt": current_login_dt,
                "end_dt": None
            })

    return segments


def cleanup_database(start_date_iso: str):
    """
    Entfernt Einträge mit falscher Kassennummer-Länge.
    In einigen Zeilen könnte nur die Kassennummer eingetragen sein
    Aufruf: arbeitszeit --bereinigen 2026-01-01
    """
    try:
        dt_obj = datetime.strptime(start_date_iso, "%Y-%m-%d")
        # SQL Server Vergleich für varchar Datum DDMMYYYY
        sql_date_limit = dt_obj.strftime("%Y%m%d")
        
        conn_str = (
            "Driver={SQL Server};"
            "SERVER=" + common.GetProfile("Server", "localhost\\sqlexpress") + ";"
            "DATABASE=" + common.GetProfile("DatabaseArbeitszeitErfassung", "Arbeitszeit") + ";"
            "trusted_connection=yes"
        )
        conn = pypyodbc.connect(conn_str)
        cursor = conn.cursor()
        
        # Löscht alles ungleiche Länge 4 ODER alte IDs '1','2' ab Datum
        query = """
        DELETE FROM ArbZ20KakomQuelle 
        WHERE (LEN(Kassennummer) <> 4 OR Kassennummer IN ('1','2'))
        AND (RIGHT(Datum,4) + SUBSTRING(Datum,3,2) + LEFT(Datum,2)) >= ?
        """
        cursor.execute(query, [sql_date_limit])
        print(f"Cleanup: {cursor.rowcount} veraltete Zeilen gelöscht.")
        conn.commit()
        conn.close()
    except Exception as e:
        print(f"Cleanup Fehler: {e}")
        

def save_to_database(rows: List[Dict[str, str]], abruf_zeit_hhmm: str) -> bool:
    """Schreibt in ArbZ20KakomQuelle (DELETE by PK, dann INSERT)."""
    try:
        connString = (
            "Driver={SQL Server};"
            "SERVER=" + common.GetProfile("Server", "localhost\\sqlexpress") + ";"
            "DATABASE=" + common.GetProfile("DatabaseArbeitszeitErfassung", "Arbeitszeit") + ";"
            "trusted_connection=yes"
        )
        conn = pypyodbc.connect(connString)
        cursor = conn.cursor()

        # OFFEN:  Nach welchen Kriterien soll gelöscht werden
        delete_sql = """
        DELETE FROM ArbZ20KakomQuelle
        WHERE Datum = ? AND Kassennummer = ? AND Mitarbeiternummer = ? AND Von = ? AND Bis = ?
        """
        delete_sql = """
        DELETE FROM ArbZ20KakomQuelle
        WHERE Datum = ? AND LEFT(Kassennummer,2) = ? AND Mitarbeiternummer = ?
        """

        insert_sql = """
        INSERT INTO ArbZ20KakomQuelle
        (Datum, Kassennummer, Mitarbeiternummer, Von, Bis, Nettoarbeitszeit, Mitarbeitername, Uhrzeit)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """

        for r in rows:
            pk = (r["Datum"], r["Kassennummer"][:2], r["Mitarbeiternummer"])        #, r["Von"], r["Bis"])  Nur die Filiale 2stellig
            debug(pk)
            cursor.execute(delete_sql, pk)

            params = (
                r["Datum"],
                r["Kassennummer"],
                r["Mitarbeiternummer"],
                r["Von"],
                r["Bis"],
                r.get("Nettoarbeitszeit") or None,
                r.get("Mitarbeitername") or None,
                abruf_zeit_hhmm,
            )
            cursor.execute(insert_sql, params)
            debug(params)

        conn.commit()
        conn.close()
        return True

    except Exception as e:
        common.LogBuch(f"Fehler beim Speichern in Datenbank: {e}", "kritisch")
        return False


def arbeitszeit(businessday: str) -> int:
    now = datetime.now()
    abrufzeit = now.strftime("%H%M")

    filialen = get_all_stores(businessday)
    if not filialen:
        common.LogBuch(f"Keine Filialen für Businessday {businessday} gefunden", "warnung")
        return 0

    flt = build_store_filter(businessday, filialen)
    actions = fetch_api_data("personaction", flt)

    if not actions:
        common.LogBuch(f"Keine personaction Daten für {businessday} gefunden", "info")
        return 0

    segments = pair_logins_logouts(actions)
    if not segments:
        common.LogBuch(
            f"Keine gepaarten LOGIN/LOGOUT (Abmeldungen) für {businessday} gefunden",
            "info",
        )
        return 0

    name_cache: Dict[str, str] = {}
    out_rows: List[Dict[str, str]] = []

    for s in segments:
        start_dt: datetime = s["start_dt"]
        end_dt: Optional[datetime] = s["end_dt"]
    
        # Hier wird die Kassennummer nach deiner Regel generiert:
        # Letzte 2 Stellen Filiale + 2 Stellen Kasse
        formated_kasse = _build_kassennummer(s["chainstoreid"], s["kassennummer"])
    
        # Falls die Kasse ungültig war (nicht 1 oder 2), überspringen wir den Datensatz
        if not formated_kasse:
            continue
    
        if end_dt is None:
            bis = "+9999"
            netto = "+000000"
        else:
            bis = _parse_time_hhmm(end_dt)
            netto = _format_netto(start_dt, end_dt)
    
        out_rows.append(
                {
                    "Datum": datetime.strptime(businessday, "%Y-%m-%d").strftime("%d%m%Y"),
                    "Kassennummer": formated_kasse, # Jetzt im Format '2501'
                    "Mitarbeiternummer": _norm(s["personid"]).zfill(6),
                    "Von": _parse_time_hhmm(start_dt),
                    "Bis": bis,
                    "Nettoarbeitszeit": netto,
                    "Mitarbeitername": fetch_person_name(_norm(s["personid"]), actions, name_cache),
                }
            )
    if not out_rows:
        common.LogBuch("Keine Arbeitszeit-Einträge nach Verarbeitung", "warnung")
        return 0

    # --- START PRINT AUSGABE ---
    print("\n" + "="*85)
    print(f"{'DATUM':<10} | {'Fil+Kasse':<9} | {'ID':<8} | {'VON':<7} | {'BIS':<7} | {'NETTO':<8} | {'MITARBEITERNAME'}")
    print("-" * 85)

    for row in out_rows:
        # Formatierung der Nettozeit von +013700 zu 01:37:00 für bessere Lesbarkeit im Print
        n = row['Nettoarbeitszeit']
        netto_pretty = f"{n[1:3]}:{n[3:5]}:{n[5:7]}" if n and len(n) == 7 else n
        
        print(f"{row['Datum']:<10} | "
              f"{row['Kassennummer']:<9} | "
              f"{row['Mitarbeiternummer']:<8} | "
              f"{row['Von']:<7} | "
              f"{row['Bis']:<7} | "
              f"{netto_pretty:<8} | "
              f"{row['Mitarbeitername']}")
    
    print("="*85 + "\n")
    # --- ENDE PRINT AUSGABE ---
        
    if save_to_database(out_rows, abrufzeit):
        common.LogBuch(f"{len(out_rows)} Arbeitszeit-Einträge gespeichert | Tag {businessday}","info",)
        return 0

    return 3


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("date", nargs="?", default=None, help="Datum oder abDatum")
    parser.add_argument("--bereinigen", metavar="STARTDATUM", help="Bereinigt alte Formate ab YYYY-MM-DD")
    args = parser.parse_args()

    if args.bereinigen:
        cleanup_database(args.bereinigen)
        if not args.date: sys.exit(0) # Beenden, wenn nur bereinigt werden sollte    
    try:
        days = _parse_businessdays_from_args()
        overall_rc = 0

        for day in days:
            common.LogBuch(f"--- Arbeitszeit  ----Verarbeite Arbeitstag: {day} Version {VERSION}---", "info")
            rc = arbeitszeit(day)
            if rc != 0:
                overall_rc = rc

        sys.exit(overall_rc)

    except Exception as e:
        msg = f"Kritischer Fehler beim Starten: {e}"
        print(msg)
        common.LogBuch(msg, "kritisch")
        sys.exit(3)
        
   
# [{'eventid': '17ac6278-f248-44f2-b0a4-0e8a0088e1cf', 'chainstoreid': '9070', 'cashboxid': '1', 'persontype': 'EMPL', 'personid': '202215', 'eventtype': 'LOGIN', 'eventdatetimeutc': '2026-03-24T11:31:16.767Z', 'eventdatetimelocal': '2026-03-24T12:31:16.767Z', 'businessday': '2026-03-24', 'procstatus': 0, 'inserteddate': '2026-03-24T11:31:22.45Z', 'lastupdate': '2026-03-24T11:31:22.45Z'}, 
# {'eventid': '39340a46-5e59-4329-98cb-2258e8ba3cdb', 'chainstoreid': '9051', 'cashboxid': '1', 'persontype': 'EMPL', 'personid': '202017', 'eventtype': 'LOGIN', 'eventdatetimeutc': '2026-03-24T10:27:11.6Z', 'eventdatetimelocal': '2026-03-24T11:27:11.6Z', 'businessday': '2026-03-24', 'procstatus': 0, 'inserteddate': '2026-03-24T10:27:14.393Z', 'lastupdate': '2026-03-24T10:27:14.393Z'}, 
# {'eventid': '9ce9a7f0-bf3d-458d-a26d-2fd15cdcb8a8', 'chainstoreid': '9070', 'cashboxid': '1', 'persontype': 'EMPL', 'personid': '202215', 'eventtype': 'LOGOUT', 'eventdatetimeutc': '2026-03-24T13:08:21.963Z', 'eventdatetimelocal': '2026-03-24T14:08:21.963Z', 'businessday': '2026-03-24', 'procstatus': 0, 'inserteddate': '2026-03-24T13:08:21.963Z', 'lastupdate': '2026-03-24T13:08:21.963Z'}, 
# {'eventid': '18beffe2-0f4c-4646-b279-37e4a6e4b8d7', 'chainstoreid': '9024', 'cashboxid': '1', 'persontype': 'EMPL', 'personid': '202518', 'eventtype': 'LOGOUT', 'eventdatetimeutc': '2026-03-24T13:00:40.82Z', 'eventdatetimelocal': '2026-03-24T14:00:40.82Z', 'businessday': '2026-03-24', 'procstatus': 0, 'inserteddate': '2026-03-24T13:00:40.82Z', 'lastupdate': '2026-03-24T13:00:40.82Z'}, 
# {'eventid': 'aa2dccf3-b56d-4fea-9b13-3802e855da1f', 'chainstoreid': '9070', 'cashboxid': '1', 'persontype': 'EMPL', 'personid': '200674', 'eventtype': 'LOGIN', 'eventdatetimeutc': '2026-03-24T11:32:12.303Z', 'eventdatetimelocal': '2026-03-24T12:32:12.303Z', 'businessday': '2026-03-24', 'procstatus': 0, 'inserteddate': '2026-03-24T11:32:18.963Z', 'lastupdate': '2026-03-24T11:32:18.963Z'}, 
# {'eventid': '325110d5-ca2d-4b58-a536-3d64d39b43c9', 'chainstoreid': '9024', 'cashboxid': '1', 'persontype': 'EMPL', 'personid': '200685', 'eventtype': 'LOGOUT', 'eventdatetimeutc': '2026-03-24T11:12:59.577Z', 'eventdatetimelocal': '2026-03-24T12:12:59.577Z', 'businessday': '2026-03-24', 'procstatus': 0, 'inserteddate': '2026-03-24T11:12:59.587Z', 'lastupdate': '2026-03-24T11:12:59.587Z'}, 
# {'eventid': 'e60514d7-4476-4f97-a3d8-47e4c661bb68', 'chainstoreid': '9025', 'cashboxid': '1', 'persontype': 'EMPL', 'personid': '200519', 'eventtype': 'LOGOUT', 'eventdatetimeutc': '2026-03-24T18:33:24.793Z', 'eventdatetimelocal': '2026-03-24T19:33:24.793Z', 'businessday': '2026-03-24', 'procstatus': 0, 'inserteddate': '2026-03-24T18:33:24.797Z', 'lastupdate': '2026-03-24T18:33:24.797Z'}, 
# {'eventid': '6eaa7a47-ed92-4c74-a2b4-4e698f214dc6', 'chainstoreid': '9025', 'cashboxid': '1', 'persontype': 'EMPL', 'personid': '202521', 'eventtype': 'LOGOUT', 'eventdatetimeutc': '2026-03-24T11:15:04.363Z', 'eventdatetimelocal': '2026-03-24T12:15:04.363Z', 'businessday': '2026-03-24', 'procstatus': 0, 'inserteddate': '2026-03-24T11:15:04.37Z', 'lastupdate': '2026-03-24T11:15:04.37Z'}, 
# {'eventid': 'e3b45e19-ca07-454b-9311-542d1fa0ee1d', 'chainstoreid': '9051', 'cashboxid': '1', 'persontype': 'EMPL', 'personid': '202506', 'eventtype': 'LOGOUT', 'eventdatetimeutc': '2026-03-24T10:30:08.31Z', 'eventdatetimelocal': '2026-03-24T11:30:08.31Z', 'businessday': '2026-03-24', 'procstatus': 0, 'inserteddate': '2026-03-24T10:30:08.313Z', 'lastupdate': '2026-03-24T10:30:08.313Z'}, 
# {'eventid': '59b57baa-d178-4b22-ad60-587113f474f8', 'chainstoreid': '9025', 'cashboxid': '1', 'persontype': 'EMPL', 'personid': '200519', 'eventtype': 'LOGIN', 'eventdatetimeutc': '2026-03-24T12:36:17.747Z', 'eventdatetimelocal': '2026-03-24T13:36:17.747Z', 'businessday': '2026-03-24', 'procstatus': 0, 'inserteddate': '2026-03-24T12:36:32.007Z', 'lastupdate': '2026-03-24T12:36:32.007Z'}, 
# {'eventid': 'f7949e9e-97f9-4cae-b163-5c2838decfbd', 'chainstoreid': '9050', 'cashboxid': '1', 'persontype': 'EMPL', 'personid': '200507', 'eventtype': 'LOGOUT', 'eventdatetimeutc': '2026-03-24T10:09:09.623Z', 'eventdatetimelocal': '2026-03-24T11:09:09.623Z', 'businessday': '2026-03-24', 'procstatus': 0, 'inserteddate': '2026-03-24T10:09:09.627Z', 'lastupdate': '2026-03-24T10:09:09.627Z'}, {'eventid': '489c89f5-7552-4429-9c02-5c481318c03a', 'chainstoreid': '9070', 'cashboxid': '1', 'persontype': 'EMPL', 'personid': '200550', 'eventtype': 'LOGOUT', 'eventdatetimeutc': '2026-03-24T13:07:32.253Z', 'eventdatetimelocal': '2026-03-24T14:07:32.253Z', 'businessday': '2026-03-24', 'procstatus': 0, 'inserteddate': '2026-03-24T13:07:32.253Z', 'lastupdate': '2026-03-24T13:07:32.253Z'}, {'eventid': 'f8ccd1fc-f5ae-4737-a6e9-5ef3eba60916', 'chainstoreid': '9050', 'cashboxid': '1', 'persontype': 'EMPL', 'personid': '200577', 'eventtype': 'LOGOUT', 'eventdatetimeutc': '2026-03-24T14:00:05.03Z', 'eventdatetimelocal': '2026-03-24T15:00:05.03Z', 'businessday': '2026-03-24', 'procstatus': 0, 'inserteddate': '2026-03-24T14:00:05.03Z', 'lastupdate': '2026-03-24T14:00:05.03Z'}, {'eventid': 'a20668d7-a0d2-4951-8cc0-628483021b2b', 'chainstoreid': '9025', 'cashboxid': '2', 'persontype': 'EMPL', 'personid': '201905', 'eventtype': 'LOGIN', 'eventdatetimeutc': '2026-03-24T06:57:32.223Z', 'eventdatetimelocal': '2026-03-24T07:57:32.223Z', 'businessday': '2026-03-24', 'procstatus': 0, 'inserteddate': '2026-03-24T06:57:35.593Z', 'lastupdate': '2026-03-24T06:57:35.593Z'}, {'eventid': '9a2118f7-848c-4279-9f3b-665c8f5f8b38', 'chainstoreid': '9024', 'cashboxid': '1', 'persontype': 'EMPL', 'personid': '200413', 'eventtype': 'LOGOUT', 'eventdatetimeutc': '2026-03-24T18:30:08.707Z', 'eventdatetimelocal': '2026-03-24T19:30:08.707Z', 'businessday': '2026-03-24', 'procstatus': 0, 'inserteddate': '2026-03-24T18:30:08.713Z', 'lastupdate': '2026-03-24T18:30:08.713Z'}, {'eventid': '727e64ff-f7d5-48fd-a7bc-7cffa9a9cf07', 'chainstoreid': '9070', 'cashboxid': '1', 'persontype': 'EMPL', 'personid': '200413', 'eventtype': 'LOGIN', 'eventdatetimeutc': '2026-03-24T11:31:38.103Z', 'eventdatetimelocal': '2026-03-24T12:31:38.103Z', 'businessday': '2026-03-24', 'procstatus': 0, 'inserteddate': '2026-03-24T11:31:49.553Z', 'lastupdate': '2026-03-24T11:31:49.553Z'}, {'eventid': '2d17f64f-2600-446d-91cd-7e07282145d3', 'chainstoreid': '9070', 'cashboxid': '1', 'persontype': 'EMPL', 'personid': '200101', 'eventtype': 'LOGOUT', 'eventdatetimeutc': '2026-03-24T11:07:11.93Z', 'eventdatetimelocal': '2026-03-24T12:07:11.93Z', 'businessday': '2026-03-24', 'procstatus': 0, 'inserteddate': '2026-03-24T11:07:11.93Z', 'lastupdate': '2026-03-24T11:07:11.93Z'}, {'eventid': 'a8aa8624-7349-4ce9-9ed4-82419a04ee7f', 'chainstoreid': '9070', 'cashboxid': '1', 'persontype': 'EMPL', 'personid': '200550', 'eventtype': 'LOGOUT', 'eventdatetimeutc': '2026-03-24T11:41:27.217Z', 'eventdatetimelocal': '2026-03-24T12:41:27.217Z', 'businessday': '2026-03-24', 'procstatus': 0, 'inserteddate': '2026-03-24T11:41:27.22Z', 'lastupdate': '2026-03-24T11:41:27.22Z'}, {'eventid': '157dc4e6-047d-4f03-98d3-8e581b5b57d9', 'chainstoreid': '9051', 'cashboxid': '1', 'persontype': 'EMPL', 'personid': '202506', 'eventtype': 'LOGIN', 'eventdatetimeutc': '2026-03-24T03:50:44.507Z', 'eventdatetimelocal': '2026-03-24T04:50:44.507Z', 'businessday': '2026-03-24', 'procstatus': 0, 'inserteddate': '2026-03-24T03:50:47.52Z', 'lastupdate': '2026-03-24T03:50:47.52Z'}, {'eventid': 'fd1340c6-bc71-4529-9e08-922643e164aa', 'chainstoreid': '9070', 'cashboxid': '1', 'persontype': 'EMPL', 'personid': '200101', 'eventtype': 'LOGIN', 'eventdatetimeutc': '2026-03-24T11:06:36.283Z', 'eventdatetimelocal': '2026-03-24T12:06:36.283Z', 'businessday': '2026-03-24', 'procstatus': 0, 'inserteddate': '2026-03-24T11:06:39.44Z', 'lastupdate': '2026-03-24T11:06:39.44Z'}, {'eventid': 'c9193fcc-1a1a-427f-9d35-9b2e010f7c64', 'chainstoreid': '9070', 'cashboxid': '1', 'persontype': 'EMPL', 'personid': '200413', 'eventtype': 'LOGOUT', 'eventdatetimeutc': '2026-03-24T13:07:41.75Z', 'eventdatetimelocal': '2026-03-24T14:07:41.75Z', 'businessday': '2026-03-24', 'procstatus': 0, 'inserteddate': '2026-03-24T13:07:41.75Z', 'lastupdate': '2026-03-24T13:07:41.75Z'}, {'eventid': 'd7d1012e-c254-4382-8b5d-9eb5ab63ffee', 'chainstoreid': '9050', 'cashboxid': '1', 'persontype': 'EMPL', 'personid': '200550', 'eventtype': 'LOGIN', 'eventdatetimeutc': '2026-03-24T13:42:19.417Z', 'eventdatetimelocal': '2026-03-24T14:42:19.417Z', 'businessday': '2026-03-24', 'procstatus': 0, 'inserteddate': '2026-03-24T13:42:22.52Z', 'lastupdate': '2026-03-24T13:42:22.52Z'}, {'eventid': 'bbbea59b-6ddb-461e-bca6-a2ea99575813', 'chainstoreid': '9050', 'cashboxid': '1', 'persontype': 'EMPL', 'personid': '200507', 'eventtype': 'LOGIN', 'eventdatetimeutc': '2026-03-24T04:21:39.49Z', 'eventdatetimelocal': '2026-03-24T05:21:39.49Z', 'businessday': '2026-03-24', 'procstatus': 0, 'inserteddate': '2026-03-24T04:21:43.28Z', 'lastupdate': '2026-03-24T04:21:43.28Z'}, {'eventid': '01ef63b2-cb62-41a1-9372-a41f37bcf309', 'chainstoreid': '9050', 'cashboxid': '1', 'persontype': 'EMPL', 'personid': '200550', 'eventtype': 'LOGOUT', 'eventdatetimeutc': '2026-03-24T18:20:10.11Z', 'eventdatetimelocal': '2026-03-24T19:20:10.11Z', 'businessday': '2026-03-24', 'procstatus': 0, 'inserteddate': '2026-03-24T18:20:10.113Z', 'lastupdate': '2026-03-24T18:20:10.113Z'}, {'eventid': '76fef0b3-4fa8-40d6-95a8-a6855d0652b9', 'chainstoreid': '9025', 'cashboxid': '2', 'persontype': 'EMPL', 'personid': '202521', 'eventtype': 'LOGIN', 'eventdatetimeutc': '2026-03-24T04:43:05.197Z', 'eventdatetimelocal': '2026-03-24T05:43:05.197Z', 'businessday': '2026-03-24', 'procstatus': 0, 'inserteddate': '2026-03-24T04:43:09.673Z', 'lastupdate': '2026-03-24T04:43:09.673Z'}, {'eventid': '289579b5-fbfc-4fe9-971b-a6edbf7e6c5b', 'chainstoreid': '9024', 'cashboxid': '1', 'persontype': 'EMPL', 'personid': '202518', 'eventtype': 'LOGIN', 'eventdatetimeutc': '2026-03-24T04:26:01.613Z', 'eventdatetimelocal': '2026-03-24T05:26:01.613Z', 'businessday': '2026-03-24', 'procstatus': 0, 'inserteddate': '2026-03-24T04:26:04.937Z', 'lastupdate': '2026-03-24T04:26:04.937Z'}, {'eventid': 'a4fbea05-65c8-4a75-8b43-b0cfabe2f678', 'chainstoreid': '9070', 'cashboxid': '1', 'persontype': 'EMPL', 'personid': '200550', 'eventtype': 'LOGIN', 'eventdatetimeutc': '2026-03-24T11:31:58.97Z', 'eventdatetimelocal': '2026-03-24T12:31:58.97Z', 'businessday': '2026-03-24', 'procstatus': 0, 'inserteddate': '2026-03-24T11:32:02.817Z', 'lastupdate': '2026-03-24T11:32:02.817Z'}, {'eventid': '750dcbd3-63c3-4a56-a8db-b54c08924efa', 'chainstoreid': '9024', 'cashboxid': '1', 'persontype': 'EMPL', 'personid': '200413', 'eventtype': 'LOGIN', 'eventdatetimeutc': '2026-03-24T13:15:14.233Z', 'eventdatetimelocal': '2026-03-24T14:15:14.233Z', 'businessday': '2026-03-24', 'procstatus': 0, 'inserteddate': '2026-03-24T13:15:18.853Z', 'lastupdate': '2026-03-24T13:15:18.853Z'}, {'eventid': 'b00e77d1-8be0-413e-9d7e-b61b49aeb489', 'chainstoreid': '9024', 'cashboxid': '1', 'persontype': 'EMPL', 'personid': '200685', 'eventtype': 'LOGIN', 'eventdatetimeutc': '2026-03-24T04:03:24.603Z', 'eventdatetimelocal': '2026-03-24T05:03:24.603Z', 'businessday': '2026-03-24', 'procstatus': 0, 'inserteddate': '2026-03-24T04:03:28.493Z', 'lastupdate': '2026-03-24T04:03:28.493Z'}, {'eventid': 'f9614b1a-ff37-4ed1-93ae-bef7d9183fae', 'chainstoreid': '9051', 'cashboxid': '1', 'persontype': 'EMPL', 'personid': '202415', 'eventtype': 'LOGIN', 'eventdatetimeutc': '2026-03-24T08:44:15.72Z', 'eventdatetimelocal': '2026-03-24T09:44:15.72Z', 'businessday': '2026-03-24', 'procstatus': 0, 'inserteddate': '2026-03-24T08:44:26.613Z', 'lastupdate': '2026-03-24T08:44:26.613Z'}, {'eventid': 'a79e4b93-84f0-4e8d-967e-c1c30462c39d', 'chainstoreid': '9025', 'cashboxid': '1', 'persontype': 'EMPL', 'personid': '201905', 'eventtype': 'LOGOUT', 'eventdatetimeutc': '2026-03-24T14:00:37.923Z', 'eventdatetimelocal': '2026-03-24T15:00:37.923Z', 'businessday': '2026-03-24', 'procstatus': 0, 'inserteddate': '2026-03-24T14:00:37.923Z', 'lastupdate': '2026-03-24T14:00:37.923Z'}, {'eventid': '94a415a4-9141-4f71-9563-c4facee4c16d', 'chainstoreid': '9024', 'cashboxid': '1', 'persontype': 'EMPL', 'personid': '202419', 'eventtype': 'LOGIN', 'eventdatetimeutc': '2026-03-24T11:45:39.197Z', 'eventdatetimelocal': '2026-03-24T12:45:39.197Z', 'businessday': '2026-03-24', 'procstatus': 0, 'inserteddate': '2026-03-24T11:45:42.763Z', 'lastupdate': '2026-03-24T11:45:42.763Z'}, {'eventid': 'c8a44e15-be4a-4277-b64c-d25f906c2f97', 'chainstoreid': '9070', 'cashboxid': '1', 'persontype': 'EMPL', 'personid': '200674', 'eventtype': 'LOGOUT', 'eventdatetimeutc': '2026-03-24T13:08:13.35Z', 'eventdatetimelocal': '2026-03-24T14:08:13.35Z', 'businessday': '2026-03-24', 'procstatus': 0, 'inserteddate': '2026-03-24T13:08:13.35Z', 'lastupdate': '2026-03-24T13:08:13.35Z'}, {'eventid': '06e656fe-30cc-427a-8edf-e1d45ac449e7', 'chainstoreid': '9051', 'cashboxid': '1', 'persontype': 'EMPL', 'personid': '202017', 'eventtype': 'LOGOUT', 'eventdatetimeutc': '2026-03-24T16:16:41.657Z', 'eventdatetimelocal': '2026-03-24T17:16:41.657Z', 'businessday': '2026-03-24', 'procstatus': 0, 'inserteddate': '2026-03-24T16:16:41.66Z', 'lastupdate': '2026-03-24T16:16:41.66Z'}, {'eventid': 'cac08461-4fbd-4625-b066-e4a085615f9e', 'chainstoreid': '9051', 'cashboxid': '1', 'persontype': 'EMPL', 'personid': '202415', 'eventtype': 'LOGOUT', 'eventdatetimeutc': '2026-03-24T10:47:55.35Z', 'eventdatetimelocal': '2026-03-24T11:47:55.35Z', 'businessday': '2026-03-24', 'procstatus': 0, 'inserteddate': '2026-03-24T10:47:55.35Z', 'lastupdate': '2026-03-24T10:47:55.35Z'}, {'eventid': '06803453-00d8-4a56-b622-ec8b79de0716', 'chainstoreid': '9070', 'cashboxid': '1', 'persontype': 'EMPL', 'personid': '200550', 'eventtype': 'LOGIN', 'eventdatetimeutc': '2026-03-24T11:41:37.833Z', 'eventdatetimelocal': '2026-03-24T12:41:37.833Z', 'businessday': '2026-03-24', 'procstatus': 0, 'inserteddate': '2026-03-24T11:41:41.283Z', 'lastupdate': '2026-03-24T11:41:41.283Z'}, {'eventid': '56abe3f2-f93d-4125-a15f-eecb6bbd19e2', 'chainstoreid': '9024', 'cashboxid': '1', 'persontype': 'EMPL', 'personid': '202419', 'eventtype': 'LOGOUT', 'eventdatetimeutc': '2026-03-24T18:30:15.797Z', 'eventdatetimelocal': '2026-03-24T19:30:15.797Z', 'businessday': '2026-03-24', 'procstatus': 0, 'inserteddate': '2026-03-24T18:30:15.797Z', 'lastupdate': '2026-03-24T18:30:15.797Z'}, {'eventid': '83fd15d7-217b-48e4-8002-f2160b54eef7', 'chainstoreid': '9050', 'cashboxid': '1', 'persontype': 'EMPL', 'personid': '200577', 'eventtype': 'LOGIN', 'eventdatetimeutc': '2026-03-24T06:47:02.04Z', 'eventdatetimelocal': '2026-03-24T07:47:02.04Z', 'businessday': '2026-03-24', 'procstatus': 0, 'inserteddate': '2026-03-24T06:47:05.23Z', 'lastupdate': '2026-03-24T06:47:05.23Z'}]



#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Arbeitsbeginn-Überwachung je Filiale
- Quelle: personaction
- Ausgabe: Tabelle (Filiale, MitarbeiterNr=personid, Anmeldezeit=frühestes LOGIN je Mitarbeiter, nur Uhrzeit)
- Datenbank: tabArbeitsBeginn01KakomAusCsv    Konfiguration steht in der samuelson2sql.ini
- Personen-Namen werden aus API: person abgefragt
Karenzzeit wird aus samuelson2sql.ini über common.py geladen.

Return-Codes:
  0 = OK
  3 = Konfig-/INI-Fehler
"""
VERSION = "1.0"

from __future__ import annotations
from datetime import datetime
from typing import Any, Dict, List, Tuple, Optional
from collections import defaultdict

import requests
import urllib3
import pypyodbc
import common

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

BASE_URL = common.GetProfile(
    "BASE_URL",
    "https://example/api/samuelson/posdata/v1.0/companies(XXXXX)"
)
USERNAME = common.GetProfile("USERNAME", "")
PASSWORD = common.GetProfile("PASSWORD", "")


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


def parse_dt(e: Dict[str, Any]) -> datetime | None:
    ts = e.get("eventdatetimelocal") or e.get("eventdatetimeutc")
    if not ts:
        return None
    try:
        return datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    except Exception:
        return None


def _split_csv(s: str) -> List[str]:
    return [x.strip() for x in (s or "").split(",") if x.strip()]


def build_store_filter(businessday: str, filialen: List[str]) -> str:
    # OData OR-Filter
    ors = " or ".join([f"chainstoreid eq '{f}'" for f in filialen])
    return f"(businessday eq {businessday}) and ({ors})"


def fetch_person_name(
    personid: str,
    actions: List[Dict[str, Any]],
    cache: Dict[str, str] | None = None,
) -> str:
    """Holt den Namen einer Person über die Person-API.

    Fix für 404 "number of keys ... does not match":
    In BC/OData ist der direkte Zugriff `person('<id>')` oft ungültig, weil die
    Entität nicht über `personid` als einzigen Schlüssel adressiert wird.
    Deshalb suchen wir per `$filter` auf der Collection `person`.

    Zusätzlich: Cache, damit pro Mitarbeiter maximal 1x gegen die API aufgelöst wird.
    Nur Namen für Personen mit del=false berücksichtigen.
    """

    pid = _norm(personid)
    if not pid:
        return ""

    if cache is not None and pid in cache:
        return cache[pid]

    # 1) Schnellster Fallback: In PersonAction-Daten nach Namen suchen
    for action in actions or []:
        if _norm(action.get("personid", "")) == pid:
            # Prüfen ob Person nicht gelöscht ist
            if action.get("del", False) is True:
                return ""  # Gelöschte Person ignorieren
                
            name_fields = [
                "personname", "employeename", "name", "fullname", "displayname",
                "firstname", "lastname",
            ]
            for field in name_fields:
                name = _norm(action.get(field, ""))
                if name:
                    if cache is not None:
                        cache[pid] = name
                    return name
            break

    # 2) API-Abfrage per Filter (kein Key-Lookup)
    name = ""
    try:
        # Versuch 1: personid als String
        person_data = fetch_api_data("person", f"personid eq '{pid}' and del eq false")
        # Versuch 2: personid als Zahl
        if not person_data and pid.isdigit():
            person_data = fetch_api_data("person", f"personid eq {pid} and del eq false")

        if person_data:
            name_fields = ["firstname", "lastname", "name", "fullname", "displayname", "personname"]
            for field in name_fields:
                name = _norm(person_data[0].get(field, ""))
                if name:
                    break
    except Exception as e:
        common.LogBuch(f"Fehler beim Holen des Personennamens für {pid}: {e}", "warnung")

    if cache is not None:
        cache[pid] = name
    return name


def save_to_database(login_data: List[Dict[str, Any]], karenz_min: int, actions: List[Dict[str, Any]]) -> bool:
    """
    Speichert die Arbeitsbeginn-Daten in der SQL-Datenbank
    Tabelle: tabArbeitsBeginn01KakomAusCsv
    
    Felder:
    - EmpfDatum varchar(8) Format 22022026 für 22.2.2026 -> Abrufdatum
    - EmpfZeit varchar(4) Format 0730 für 07:30 -> Abrufzeit
    - Filiale varchar(4) z.B. 9024
    - PersNr varchar(6) Personalnummer 6stellig
    - BuchZeit nchar(5) Format +0522 für 5:22 Uhr Arbeitsbeginn
    - Name varchar(32) Mitarbeitername -> leer lassen, wenn nicht gefunden
    - KarenzZeit nchar(2) aus der .ini z.B. 5
    """
    try:
        # Datenbankverbindung mit DatabaseArbeitszeit öffnen
        connString = ("Driver={SQL Server};" 
                              "SERVER=" + common.GetProfile("Server","localhost\\sqlexpress") +";" 
                              "DATABASE=" + common.GetProfile("DatabaseArbeitszeit","business") +";" 
                              "trusted_connection=yes")
        conn = pypyodbc.connect(connString)
        cursor = conn.cursor()
        
        # Cache für Personennamen (pro Lauf)
        mitarbeiter_names: Dict[str, str] = {}

        for record in login_data:
            # Alte Datensätze für diese Filiale und Personalnummer löschen
            delete_sql = """
            DELETE FROM tabArbeitsBeginn01KakomAusCsv 
            WHERE Filiale = ? AND PersNr = ?
            """
            cursor.execute(delete_sql, (record['filiale'], record['mitarbeiter_nr']))
            
            # Daten formatieren
            empf_datum = datetime.strptime(record['businessday'], '%Y-%m-%d').strftime('%d%m%Y')  # 2026-02-22 -> 22022026
            empf_zeit = datetime.now().strftime('%H%M')  # Aktuelle Abrufzeit
            buch_zeit = '+' + record['anmeldezeit'].strftime('%H%M')  # +0730
            pers_nr = record['mitarbeiter_nr'].zfill(6)  # 6-stellig machen
            karenz_zeit = str(karenz_min)  # Ohne Vornull
            
            # Mitarbeiternamen aus API holen
            mitarbeiter_name = fetch_person_name(record['mitarbeiter_nr'], actions, mitarbeiter_names)
            
            # SQL-Insert vorbereiten
            sql = """
            INSERT INTO tabArbeitsBeginn01KakomAusCsv 
            (EmpfDatum, EmpfZeit, Filiale, PersNr, BuchZeit, Name, KarenzZeit)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """
            
            # Parameter für das Insert
            params = (
                empf_datum,
                empf_zeit,
                record['filiale'],
                pers_nr,
                buch_zeit,
                mitarbeiter_name,  # Jetzt mit echtem Namen
                karenz_zeit
            )
            
            # SQL ausführen
            cursor.execute(sql, params)
            # common.LogBuch(f"Arbeitsbeginn gespeichert: Filiale {record['filiale']}, PersNr {pers_nr}, BuchZeit {buch_zeit}", "")
        
        # Transaktion commiten
        conn.commit()
        conn.close()
        return True
        
    except Exception as e:
        common.LogBuch(f"Fehler beim Speichern in Datenbank: {e}", "kritisch")
        return False


def get_all_stores(businessday: str) -> List[str]:
    """
    Läd alle verfügbaren Filialen für den aktuellen Tag aus der API
    """
    try:
        # Zuerst alle PersonAction-Daten für den Tag laden ohne Filialfilter
        actions = fetch_api_data("personaction", f"businessday eq {businessday}")
        
        # Eindeutige Filialen extrahieren
        stores = set()
        for action in actions:
            store = _norm(action.get("chainstoreid", ""))
            if store:
                stores.add(store)
        
        return sorted(list(stores))
    except Exception as e:
        common.LogBuch(f"Fehler beim Laden der Filialen: {e}", "kritisch")
        return []


def run_check() -> int:
    # Karenzzeit aus samuelson2sql.ini laden
    karenz_raw = common.GetProfile("Karenzzeit", "5")
    karenz_min = int(karenz_raw) if karenz_raw else 5

    now = datetime.now()
    businessday = now.strftime("%Y-%m-%d")

    # Alle verfügbaren Filialen für den aktuellen Tag laden
    filialen = get_all_stores(businessday)
    
    if not filialen:
        common.LogBuch("Keine Filialen für den aktuellen Tag gefunden", "warnung")
        return 0

    # PersonAction laden (alle gefundenen Filialen)
    flt = build_store_filter(businessday, filialen)
    actions = fetch_api_data("personaction", flt)

    # earliest_login[(filiale, personid)] = datetime
    earliest_login: Dict[Tuple[str, str], datetime] = {}

    for e in actions:
        if _norm(e.get("persontype", "")).upper() != "EMPL":
            continue
        if _norm(e.get("eventtype", "")).upper() != "LOGIN":
            continue

        store = _norm(e.get("chainstoreid", ""))
        personid = _norm(e.get("personid", ""))

        if not store or not personid:
            continue

        dt = parse_dt(e)
        if not dt:
            continue

        key = (store, personid)
        if key not in earliest_login or dt < earliest_login[key]:
            earliest_login[key] = dt

    # Ausgabe-Tabelle
    print(f"\nLOGIN-Check | Businessday {businessday}")
    print(f"INI: Karenzzeit={karenz_min} min (aus samuelson2sql.ini)")
    print(f"Gefundene Filialen: {', '.join(filialen)} ({len(filialen)} Stück)")

    print("-" * 70)
    print(f"{'Filiale':<6} | {'MitarbeiterNr':<12} | {'Anmeldezeit':<8} | {'Name':<20}")
    print("-" * 70)

    by_store = defaultdict(list)
    for (store, personid), dt in earliest_login.items():
        by_store[store].append((personid, dt.strftime("%H:%M:%S")))

    # Daten für Datenbank speichern
    db_data = []
    
    for store in filialen:
        if store in by_store:
            by_store[store].sort(key=lambda x: x[1])
            for personid, t in by_store[store]:
                # Mitarbeiternamen holen
                mitarbeiter_name = fetch_person_name(personid, actions)
                print(f"{store:<6} | {personid:<12} | {t:<8} | {mitarbeiter_name:<20}")
                
                # Für Datenbank vorbereiten
                full_datetime = datetime.strptime(f"{businessday} {t}", "%Y-%m-%d %H:%M:%S")
                db_data.append({
                    'filiale': store,
                    'mitarbeiter_nr': personid,
                    'anmeldezeit': full_datetime,
                    'businessday': businessday
                })
        else:
            print(f"{store:<6} | {'-':<12} | {'-':<8} | {'-':<20}")

    print("-" * 70)

    # In Datenbank speichern
    if db_data:
        if save_to_database(db_data, karenz_min, actions):
            # print(f"\n{len(db_data)} Arbeitsbeginn-Einträge in Datenbank gespeichert.")
            common.LogBuch(f"{len(db_data)} Arbeitsbeginn-Einträge gespeichert", "")
        else:
            print("\nFehler beim Speichern in Datenbank!")
            return 3
    else:
        print("\nKeine Arbeitsbeginn-Daten zum Speichern gefunden.")

    ok_msg = f"Arbeitsbeginn-Überwachung abgeschlossen. | Tag {businessday}"
    # print("\n" + ok_msg)
    common.LogBuch(ok_msg, "info")
    return 0


if __name__ == "__main__":
    try:
        rc = run_check()
    except Exception as e:
        msg = f"Konfig/Runtime Fehler: {e}"
        print(msg)
        common.LogBuch(msg, "kritisch")
        rc = 3

    raise SystemExit(rc)



#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Transaktionsbericht (ohne Kassierer)
- Quelle: POSJournalHeader, POSJournalLine, POSJournalPayment, POSJournalVAT
- Gruppierung: (Tag/Buchungstag, Filiale, Kasse)
- Erzeugt 37 Transaktionscodes (so weit aus Daten ableitbar; sonst 0)
- DB-Index/Key: Tag, Filiale, Kasse, TransaktBez

Voraussetzungen:
- common.py stellt bereit: GetProfile(), dboeffnen(), conn, LogBuch()
- samuelson2sql.ini liegt neben Script/EXE (wie in common.py)

00670 (Im Haus)  unter vorbehalt eingebaut. # wenn die Zuordnung:
    servicearea Werte COUNTER vorkommen (z. B. TABLE, TAKEAWAY, DELIVERY) ist es noch genauer
es fehlen: 03018 (schublade)  keine Action in den json-files gefunden

4.2  Eingebaut:
 - 03200 / 03250 (Kassen Soll/Ist Bar/Scheck)
 - 03501 (Gutschein Einlösung)
 - 01185 / 01201 / 01202 / 01301 / 01302 (Kreditkunde MWST/Netto)
 - 03007 (Fehlbon)
4.3 Retouren neu berechnet
4.11 Retouren-Fix: SHIP/AMOR/PICK/RSRV komplett ausgeschlossen,
     'amount < 0' nicht mehr als Retouren-Kriterium (Rabatte/Pfand sind keine Retouren)
4.12 02000 zählt jetzt nur valide Bons (receipts_closed), 02001 entfernt
4.13 04000: EC-CASH als Zahlungsart erkannt
4.14 03100/03200: kassen_soll = Z-Report TURNOVER_EXPECTED EURO
     03250: kassen_ist = Z-Report TURNOVER_ACTUAL EURO
     22100: Bon-Logik = KASSEN_IST - (WECHSELGELD_START - BANKGELD + BARZAHLUNG_SOLL)
     03016: Wechselgeld = B-Report BALANCE_ACTUAL EURO
4.15 Für die Kasse auf BON-Logic umgestellt,
     kassen ist wird aus dem Z-Bericht des vergangenen Arbeitstages geholt            Zunächst fertige Version!!!
4.16 Match_Code verbessert
"""

import os
import re
from typing import Any, Dict, List, Tuple
import requests
import urllib3
import common
from collections import defaultdict
from datetime import datetime, time
from zoneinfo import ZoneInfo

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

VERSION = "4.16"
DEBUG = False

# ---------------------------------------------------------------------------
# Codes (5-stellig) -> Bezeichnung (Bereinigt ohne Code-Klammern)
# ---------------------------------------------------------------------------
MATCH_CODES: Dict[str, str] = {
    "00200": "RABATT 35%", # hinzugefügt
    "00202": "BONUS 100%", # hinzugefügt
    "00203": "TgTg 100%",
    "00204": "RABATT", # hinzugefügt
    "00205": "RABATT 5%",
    "00206": "RABATT 10%",
    "00207": "RABATT 15%",
    "00208": "RABATT 20%", # hinzugefügt
    "00210": "RABATT 50%",
    "00211": "RABATT ?",
    "00321": "KEIN RÜCKGELD", # hinzugefügt
    "00350": "MWSTUMS-Ermäßigt(350)",
    "00351": "MWSTUMS-Normal(351)",
    "00400": "MWST ermäßigt(400)",
    "00401": "MWST normal(401)",
    "00450": "MWST-SFT",
    "00650": "GES.BESTELLUNG(650)",
    "00660": "Außer Haus(660)",
    "00670": "Im Haus(670)",
    "00700": "GES.ZAHLUNG",
    "00850": "KEINE PROVISION",
    "01000": "STORNO in Regist.",
    "01030": "ZW.SUM-STORNO", # hinzugefügt
    "01185": "Kreditkunde MWST-TL",
    "01201": "Kreditkunde MWSTUMS1",
    "01202": "Kreditkunde MWSTUMS2",
    "01301": "Kreditkunde MWST 1",
    "01302": "Kreditkunde MWST 2",
    "02000": "KUNDE",
    "02001": "Kunde pro Stunde",
    "02400": "ANZAHLUNG",
    "02500": "ANZAHLUNG (-)",
    "03000": "BAR UMSATZ(3000)",
    "03001": "GutscheinVK", # hinzugefügt
    "03007": "Fehlbon",
    "03009": "sonstige Ausgaben", # hinzugefügt
    "03016": "WECHSELGELD(3016)",
    "03017": "BANKGELD(3017)",
    "03018": "Schublade",
    "03019": "CCD(3019)",
    "03100": "KASSEN-SOLL BAR(3100)",
    "03200": "KASSEN-SOLL BAR/SCHECK(3200)",
    "03213": "Gutschein EC Soll", # hinzugefügt
    "03250": "KASSEN-IST BAR/SCHECK",
    "03501": "Gutschein Einlösung",
    "04000": "KREDIT/ ec- Cash(4000)",
    "04002": "Gutschein VK mit EC", # hinzugefügt
    "04500": "CHARGE(4500)",
    "06000": "NET.UMS1(6000)",
    "06001": "NET.UMS(6002)",
    "09100": "NETTO ARBEITSZEIT",
    "20000": "SCHNITT(20000)",
    "20020": "KUNDE PRO STUNDE(20020)",
    "22100": "KASSEN-DIFFERENZ(22100)",
    "33101": "RETOUREN(33101)",
    "56000": "INSGESAMT ENTHALTENE MWST.(",
    "57000": "NETTO TL(5700)",
    "73100": "1 Cent", # hinzugefügt
    "73101": "2 Cent", # hinzugefügt
    "73102": "5 Cent", # hinzugefügt
    "73103": "10 Cent", # hinzugefügt
    "73104": "20 Cent", # hinzugefügt
    "73105": "50 Cent", # hinzugefügt
    "73200": "1 €", # hinzugefügt
    "73201": "2 €", # hinzugefügt
    "73202": "5 €", # hinzugefügt
    "73203": "10 €", # hinzugefügt
    "73204": "20 €", # hinzugefügt
    "08000": "ZWSNETTO"
}

# ---------------------------------------------------------------------------
# API Konfig
# ---------------------------------------------------------------------------
BASE_URL = common.GetProfile("BASE_URL","https://example/api/samuelson/posdata/v1.0/companies(XXXXX)")
USERNAME = common.GetProfile("USERNAME", "")
PASSWORD = common.GetProfile("PASSWORD", "")


# ---------------------------------------------------------------------------
# Hilfsfunktionen
# ---------------------------------------------------------------------------
def _pad(text: str, length: int) -> str:
    s = (text or "").strip()
    if len(s) < length:
        s = s + " " * (length - len(s))
    return s[:length]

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

def build_date_filter(report_date: str) -> str:
    # Filtert nun ausschließlich nach dem Geschäftstag für alle Filialen
    return f"enterbusinessday eq {report_date}"

def fetch_by_salerowids(endpoint: str, salerowids: List[str]) -> List[Dict[str, Any]]:
    """Holt Daten für bestimmte salerowids via OR-Filter, fallback auf Vollabruf + Python-Filter."""
    if not salerowids:
        return []

    all_rows: List[Dict[str, Any]] = []
    try:
        chunk_size = 20
        for i in range(0, len(salerowids), chunk_size):
            chunk = salerowids[i:i+chunk_size]
            or_conditions = " or ".join([f"salerowid eq {sid}" for sid in chunk])
            rows = fetch_api_data(endpoint, f"({or_conditions})")
            all_rows.extend(rows)
        return all_rows
    except Exception as e:
        common.LogBuch(f"OR-Filter Fallback {endpoint}: {e}", "warnung")

    # Fallback: alles holen und filtern
    rows = fetch_api_data(endpoint, "")
    sid_set = set(salerowids)
    return [r for r in rows if r.get("salerowid") in sid_set]



def _split_id_list(raw: str) -> List[str]:
    """Split a property value that contains a list of GUIDs/IDs (comma/semicolon/whitespace separated)."""
    if not raw:
        return []
    parts = re.split(r"[;,\s]+", str(raw).strip())
    return [p.strip() for p in parts if p.strip()]

def fetch_by_ids(endpoint: str, field_name: str, ids: List[str]) -> List[Dict[str, Any]]:
    """Generic OR-fetch for string IDs (e.g., GUIDs) in OData."""
    if not ids:
        return []
    all_rows: List[Dict[str, Any]] = []
    chunk_size = 20
    for i in range(0, len(ids), chunk_size):
        chunk = ids[i:i+chunk_size]
        or_conditions = " or ".join([f"{field_name} eq {_id}" for _id in chunk])
        rows = fetch_api_data(endpoint, f"({or_conditions})")
        all_rows.extend(rows)
    return all_rows

def fetch_personactions(report_date: str, chainstore_id: str = "") -> List[Dict[str, Any]]:
    filters = [f"businessday eq {report_date}"]
    if chainstore_id:
        filters.append(f"chainstoreid eq '{chainstore_id}'")
    return fetch_api_data("personaction", " and ".join(filters))
def fetch_posreport_balances(report_date: str) -> tuple:
    """\
    Liest Kassen-"Systemwerte" aus POSReportHeader + POSReportLine (+ LineInfo als Fallback).

    Hintergrund (wichtig für die korrekte Interpretation):
      - Z-Reports enthalten NICHT immer BALANCE_EXPECTED/BALANCE_ACTUAL (Wechselgeld/Kassenstand).
        Häufig ist im Z nur die BALANCE_DIFFERENCE vorhanden; die Z-Header referenzieren dann die zugehörigen
        X-Reports (Property: XRegisters). Die eigentlichen Kassenstände stehen im X-Report (und/oder in LineInfo).
      - Bankgeld (Entnahmen/Einzahlungen, z.B. Safebag) wird über TURNOVER_* mit paymentmediumcode=EURO geführt.
      - EC-CASH wird über TURNOVER_* mit paymentmediumcode=EC-CASH geführt (nicht über BALANCE_*).

    Rückgabe (jeweils Dict[(day, filiale, kasse)] -> float):
      wechselgeld_by_grp   : Startbestand/Wechselgeld
                           -> bevorzugt Vortag: letzter Report (Z/X) BALANCE_ACTUAL EURO (Line oder LineInfo)
                           -> Fallback: B-Report am selben Tag BALANCE_ACTUAL EURO
      kassen_ist_by_grp    : Kasse IST (gezählt)         -> primär X-Report BALANCE_ACTUAL EURO (Line/LineInfo)
      kassen_soll_by_grp   : Kasse SOLL (erwartet)       -> primär X-Report BALANCE_EXPECTED EURO (Line/LineInfo)
      bankgeld_by_grp      : Bankgeld (Entnahme/Einz.)   -> Z-Report TURNOVER_ACTUAL EURO
      bareinnahme_soll_by_grp: Barzahlung SOLL (Bon-Logik) -> Z-Report TURNOVER_EXPECTED EURO
      kassen_diff_by_grp   : Kassen-Differenz            -> Z-Report BALANCE_DIFFERENCE EURO
    """
    rpt_headers = fetch_api_data("posreportheader", f"businessday eq {report_date}")
    if not rpt_headers:
        return (
            defaultdict(float),
            defaultdict(float),
            defaultdict(float),
            defaultdict(float),
            defaultdict(float),
            defaultdict(float),
        )

    rpt_rowids = [h.get("reportrowid") for h in rpt_headers if h.get("reportrowid")]

    # Lines + LineInfo für alle Reports dieses Tages laden
    rpt_lines = fetch_by_ids("posreportline", "reportrowid", rpt_rowids) if rpt_rowids else []
    rpt_infos = fetch_by_ids("posreportlineinfo", "reportrowid", rpt_rowids) if rpt_rowids else []

    lines_by_rrid = defaultdict(list)
    for rl in rpt_lines:
        lines_by_rrid[rl.get("reportrowid")].append(rl)

    infos_by_rrid = defaultdict(list)
    for ri in rpt_infos:
        infos_by_rrid[ri.get("reportrowid")].append(ri)

    # Header-Props (für Z->X Registers)
    hdr_props = fetch_by_ids("posreportheaderprop", "reportrowid", rpt_rowids) if rpt_rowids else []
    props_by_rrid = defaultdict(list)
    for hp in hdr_props:
        props_by_rrid[hp.get("reportrowid")].append(hp)

    def _sum(items: List[Dict[str, Any]], payment_code: str, line_type: str) -> float:
        s = 0.0
        for it in items:
            if str(it.get("paymentmediumcode", "")).upper().strip() != payment_code:
                continue
            if str(it.get("reportlinetype", "")).upper().strip() != line_type:
                continue
            s += float(it.get("amountvalue", 0) or 0)
        return s

    def get_amount(rrid: str, payment_code: str, line_type: str) -> float:
        """Preferiert POSReportLine, sonst Fallback auf POSReportLineInfo."""
        amt = _sum(lines_by_rrid.get(rrid, []), payment_code, line_type)
        if amt != 0.0:
            return amt
        return _sum(infos_by_rrid.get(rrid, []), payment_code, line_type)

    def get_x_registers(z_rrid: str) -> List[str]:
        """Liest XRegisters[] aus POSReportHeaderProp für einen Z-Report."""
        xs: List[str] = []
        for hp in props_by_rrid.get(z_rrid, []):
            if str(hp.get("propertyid", "")).strip() != "XRegisters":
                continue
            v = str(hp.get("value", "")).strip()
            if v:
                xs.append(v)
        return xs

    wechselgeld_by_grp = defaultdict(float)
    kassen_ist_by_grp = defaultdict(float)
    kassen_soll_by_grp = defaultdict(float)
    bankgeld_by_grp = defaultdict(float)
    bareinnahme_soll_by_grp = defaultdict(float)
    kassen_diff_by_grp = defaultdict(float)

    # --- helper: letzten Arbeitstag < report_date ermitteln (für Wechselgeld-Start) ---
    # "Arbeitstag" = der letzte Tag VOR report_date, für den es einen Abschluss (Z oder X) gibt.
    # Damit werden Wochenenden/Feiertage automatisch übersprungen (weil es dort keinen ReportHeader gibt).
    try:
        rd = datetime.strptime(str(report_date), "%Y-%m-%d").date()
    except Exception:
        rd = None


    # --- Tageswerte ---
    for rh in rpt_headers:
        day = str(rh.get("businessday", ""))[:10]
        filiale = str(rh.get("chainstoreid", "")).strip() or "0000"
        kasse = str(rh.get("cashboxid", "")).strip().zfill(2)[:2]
        rtype = str(rh.get("reporttype", "")).upper().strip()
        rrid = rh.get("reportrowid", "")
        grp_key = (day, filiale, kasse)

        # Wechselgeld-Fallback aus B-Report am selben Tag
        if rtype == "B":
            b_amt = get_amount(rrid, "EURO", "BALANCE_ACTUAL")
            if b_amt and wechselgeld_by_grp.get(grp_key, 0.0) == 0.0:
                wechselgeld_by_grp[grp_key] = b_amt
            continue

        if rtype != "Z":
            continue

        # Bankgeld + Kasse-Diff kommen (bei dir) tatsächlich im Z an.
        kassen_diff_by_grp[grp_key] = get_amount(rrid, "EURO", "BALANCE_DIFFERENCE")
        bankgeld_by_grp[grp_key] += get_amount(rrid, "EURO", "TURNOVER_ACTUAL")
        bareinnahme_soll_by_grp[grp_key] += get_amount(rrid, "EURO", "TURNOVER_EXPECTED")

        # Kasse SOLL/IST stehen oft im X-Report, nicht im Z.
        soll_z = get_amount(rrid, "EURO", "BALANCE_EXPECTED")
        ist_z = get_amount(rrid, "EURO", "BALANCE_ACTUAL")

        if soll_z or ist_z:
            if soll_z:
                kassen_soll_by_grp[grp_key] = soll_z
            if ist_z:
                kassen_ist_by_grp[grp_key] = ist_z
        else:
            for x_rrid in get_x_registers(rrid):
                kassen_soll_by_grp[grp_key] += get_amount(x_rrid, "EURO", "BALANCE_EXPECTED")
                kassen_ist_by_grp[grp_key] += get_amount(x_rrid, "EURO", "BALANCE_ACTUAL")

        # --- Startbestand (Wechselgeld) aus letztem Arbeitstag (< report_date) ---
    # Pro (Filiale,Kasse) suchen wir rückwärts den letzten Tag, der einen Z/X-Report mit
    # BALANCE_ACTUAL (EURO) enthält. Tage ohne Reports (Wochenende/Feiertag) werden übersprungen.
    if rd is not None:
        # Gruppen, für die wir einen Bericht erzeugen (mindestens Z-Header am report_date vorhanden)
        fc_keys = set()
        for rh in rpt_headers:
            if str(rh.get("businessday", ""))[:10] != str(report_date):
                continue
            rt = str(rh.get("reporttype", "")).upper().strip()
            if rt != "Z":
                continue
            filiale = str(rh.get("chainstoreid", "")).strip() or "0000"
            kasse = str(rh.get("cashboxid", "")).strip().zfill(2)[:2]
            fc_keys.add((filiale, kasse))

        def _parse_dt_any(h: Dict[str, Any]) -> datetime:
            try:
                return datetime.fromisoformat(str(h.get("reportdatetime") or h.get("reportdatetimeutc")).replace("Z", "+00:00"))
            except Exception:
                return datetime.min

        for (filiale, kasse) in sorted(fc_keys):
            found = False
            chosen_day = ""
            chosen_rrid = ""
            chosen_rt = ""
            chosen_dt = None
            chosen_amt = 0.0

            for back in range(1, 31):  # bis 30 Tage zurück
                day_obj = rd.fromordinal(rd.toordinal() - back)
                day_str = day_obj.strftime("%Y-%m-%d")

                day_headers = fetch_api_data("posreportheader", f"businessday eq {day_str}") or []
                # nur gleiche Filiale/Kasse, nur Z/X
                candidates = []
                for h in day_headers:
                    if (str(h.get("chainstoreid", "")).strip() or "0000") != filiale:
                        continue
                    if (str(h.get("cashboxid", "")).strip().zfill(2)[:2]) != kasse:
                        continue
                    rt = str(h.get("reporttype", "")).upper().strip()
                    if rt in ("Z", "X"):
                        candidates.append(h)

                if not candidates:
                    continue

                rowids = [h.get("reportrowid") for h in candidates if h.get("reportrowid")]
                if not rowids:
                    continue

                day_lines = fetch_by_ids("posreportline", "reportrowid", rowids)
                day_infos = fetch_by_ids("posreportlineinfo", "reportrowid", rowids)

                day_lines_by = defaultdict(list)
                day_infos_by = defaultdict(list)
                for rl in day_lines:
                    day_lines_by[rl.get("reportrowid")].append(rl)
                for ri in day_infos:
                    day_infos_by[ri.get("reportrowid")].append(ri)

                def has_balance_actual(rrid: str) -> bool:
                    # zählt auch 0.00 als "vorhanden", solange ein Datensatz existiert
                    for it in day_lines_by.get(rrid, []):
                        if str(it.get("paymentmediumcode", "")).upper().strip() == "EURO" and str(it.get("reportlinetype", "")).upper().strip() == "BALANCE_ACTUAL":
                            return True
                    for it in day_infos_by.get(rrid, []):
                        if str(it.get("paymentmediumcode", "")).upper().strip() == "EURO" and str(it.get("reportlinetype", "")).upper().strip() == "BALANCE_ACTUAL":
                            return True
                    return False

                def sum_balance_actual(rrid: str) -> float:
                    s = 0.0
                    for it in day_lines_by.get(rrid, []):
                        if str(it.get("paymentmediumcode", "")).upper().strip() == "EURO" and  str(it.get("reportlinetype", "")).upper().strip() == "BALANCE_ACTUAL":
                            s += float(it.get("amountvalue", 0) or 0)
                    if s != 0.0:
                        return s
                    # fallback infos
                    s2 = 0.0
                    for it in day_infos_by.get(rrid, []):
                        if str(it.get("paymentmediumcode", "")).upper().strip() == "EURO" and  str(it.get("reportlinetype", "")).upper().strip() == "BALANCE_ACTUAL":
                            s2 += float(it.get("amountvalue", 0) or 0)
                    return s2

                valid = [h for h in candidates if has_balance_actual(h.get("reportrowid"))]
                if not valid:
                    # Es gab Reports an diesem Tag, aber keine BALANCE_ACTUAL-Datensätze → weiter zurück suchen
                    continue

                # Z bevorzugen, aber nur unter den validen; innerhalb Typ: letzter Zeitstempel
                z_valid = [h for h in valid if str(h.get("reporttype", "")).upper().strip() == "Z"]
                pool = z_valid if z_valid else valid
                best = max(pool, key=_parse_dt_any)

                chosen_day = day_str
                chosen_rrid = best.get("reportrowid")
                chosen_rt = str(best.get("reporttype", "")).upper().strip()
                chosen_dt = best.get("reportdatetime") or best.get("reportdatetimeutc")
                chosen_amt = sum_balance_actual(chosen_rrid)
                found = True
                break

            # Debug
            if os.getenv("DEBUG_WECHSELGELD", "") == "1":
                if found:
                    print(f"[DEBUG] Wechselgeld-Start fuer {report_date} Filiale {filiale} Kasse {kasse}: prev_workday={chosen_day} reporttype={chosen_rt} reportdatetime={chosen_dt} reportrowid={chosen_rrid} amount={chosen_amt:.2f}")
                else:
                    print(f"[DEBUG] Wechselgeld-Start fuer {report_date} Filiale {filiale} Kasse {kasse}: KEIN VORREPORT (30 Tage) -> amount=0.00")

            # Immer setzen (auch 0.00) und immer den B-Fallback überschreiben
            wechselgeld_by_grp[(report_date, filiale, kasse)] = float(chosen_amt) if found else 0.0

    return wechselgeld_by_grp, kassen_ist_by_grp, kassen_soll_by_grp, bankgeld_by_grp, bareinnahme_soll_by_grp, kassen_diff_by_grp
def compute_schublade_counts(personactions: List[Dict[str, Any]]) -> Dict[Tuple[str, str, str], float]:
    """
    Zählt Schubladen-Events aus PersonAction pro (businessday, filiale, kasse).
    Robust: sucht in eventtype nach DRAWER/SCHUBL/OPEN.
    """
    counts = defaultdict(float)

    for e in personactions:
        day = str(e.get("businessday", "")).strip()
        filiale = str(e.get("chainstoreid", "")).strip() or "0000"
        kasse = str(e.get("cashboxid", "")).strip().zfill(2)[:2]
        etype = str(e.get("eventtype", "")).upper().strip()

        if not (day and filiale and kasse and etype):
            continue

        # typische Varianten: DRAWEROPEN, CASHDRAWEROPEN, OPENDRAWER, etc.
        if ("DRAWER" in etype or "SCHUBL" in etype) and ("OPEN" in etype or "AUF" in etype):
            counts[(day, filiale, kasse)] += 1.0

    return counts



def compute_nettoarbeitszeit_seconds(personactions: List[Dict[str, Any]]) -> Dict[Tuple[str, str, str], float]:
    """
    Ergebnis: {(businessday, filiale, kasse): sekunden}
    - LOGIN/LOGOUT pro personid gepaart
    - offene LOGINs werden bis 23:59:59 local geschlossen
    """
    per_person = defaultdict(list)
    tz = ZoneInfo("Europe/Berlin")   

    for e in personactions:
        day = str(e.get("businessday", "")).strip()
        filiale = str(e.get("chainstoreid", "")).strip() or "0000"
        kasse = str(e.get("cashboxid", "")).strip().zfill(2)[:2]
        person = str(e.get("personid", "")).strip()
        etype = str(e.get("eventtype", "")).upper().strip()

        ts = e.get("eventdatetimelocal") or e.get("eventdatetimeutc")
        if not (day and filiale and kasse and person and etype and ts):
            continue

        try:
            dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
            # dt auf Europe/Berlin normalisieren und "aware" machen
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=tz)
            else:
                dt = dt.astimezone(tz)
        except Exception:
            continue
        per_person[(day, filiale, kasse, person)].append((dt, etype))

    result = defaultdict(float)

    for (day, filiale, kasse, person), evs in per_person.items():
        evs.sort(key=lambda x: x[0])

        # Tagesende in "local" Annahme: businessday 23:59:59
        try:
            day_dt = datetime.strptime(day, "%Y-%m-%d").date()
            day_end = datetime.combine(day_dt, time(23, 59, 59), tzinfo=tz)
        except Exception:
            day_end = evs[-1][0]  # fallback

        last_login = None
        for dt, etype in evs:
            if etype == "LOGIN":
                last_login = dt
            elif etype == "LOGOUT":
                if last_login is not None and dt >= last_login:
                    result[(day, filiale, kasse)] += (dt - last_login).total_seconds()
                    last_login = None
                else:
                    # LOGOUT ohne vorherigen LOGIN -> ignorieren
                    pass

        # Offene LOGIN Session bis Tagesende schließen
        if last_login is not None and day_end >= last_login:
            result[(day, filiale, kasse)] += (day_end - last_login).total_seconds()

    return result



# ---------------------------------------------------------------------------
# Kern: Aggregation pro (Tag, Filiale, Kasse)
# ---------------------------------------------------------------------------
def build_transaktions_report(
    headers: List[Dict[str, Any]],
    lines: List[Dict[str, Any]],
    payments: List[Dict[str, Any]],
    vats: List[Dict[str, Any]],
    arbeit_secs_by_grp: Dict[Tuple[str, str, str], float],
    z_count_by_grp: Dict[Tuple[str, str, str], float], 
    schublade_by_grp: Dict[Tuple[str, str, str], float],
    cash_ist_by_grp: Dict[Tuple[str, str, str], float],
    kassen_soll_by_grp: Dict[Tuple[str, str, str], float],
    wechselgeld_by_grp: Dict[Tuple[str, str, str], float],
    bankgeld_by_grp: Dict[Tuple[str, str, str], float],
    bareinnahme_soll_by_grp: Dict[Tuple[str, str, str], float], 
    kassen_diff_by_grp: Dict[Tuple[str, str, str], float],
    returns_z_by_grp: Dict[Tuple[str, str, str], Tuple[float, float]],
) -> List[Dict[str, Any]]:

    # Index header by salerowid
    header_by_sale: Dict[str, Dict[str, Any]] = {h["salerowid"]: h for h in headers if h.get("salerowid")}

    # Gruppen: (Tag_dt, Filiale, Kasse) -> aggregates
    grp = defaultdict(lambda: {
        "sales_amount": 0.0,
        "sales_qty": 0.0,
        "storno_amount": 0.0,
        "storno_count": 0.0,
        
        # für 00670
        "instore_amount": 0.0,
        "instore_count": 0.0,
        "takeaway_amount": 0.0,
        "takeaway_count": 0.0,
        
        # Anzahlung Felder
        "anzahlung_plus_amt": 0.0,
        "anzahlung_plus_qty": 0.0,
        "anzahlung_minus_amt": 0.0,
        "anzahlung_minus_qty": 0.0,        

        # Rabatt   WICHTIG: in den SALES finide icjh nur disc_100 und disc_500
        "disc_100_amount": 0.0,
        "disc_100_qty": 0.0,
        "disc_10_amount": 0.0,
        "disc_10_qty": 0.0,
        "disc_5_amount": 0.0,
        "disc_5_qty": 0.0,

        "bar_paid": 0.0,
        "bar_count": 0.0,
        "change_total": 0.0,
        "change_count": 0.0,

        "bank_paid": 0.0,
        "bank_count": 0.0,
        "credit_paid": 0.0,
        "credit_count": 0.0,
        "charge_paid": 0.0,
        "charge_count": 0.0,
        "mwst_sft": 0.0,              # 00450: MWST-SFT (alle VAT-% ungleich 7/19)
        "ccd_paid": 0.0,
        "ccd_count": 0.0,

        # 03501 Gutschein
        "voucher_paid": 0.0,
        "voucher_count": 0.0,

        # Kreditkunde-Flags/Aggregate (01185/01201/01202/01301/01302)
        "kredit_paid": 0.0,
        "kredit_count": 0.0,
        "kredit_vat_total": 0.0,
        "kredit_vat_7": 0.0,
        "kredit_vat_19": 0.0,
        "kredit_netto_7": 0.0,
        "kredit_netto_19": 0.0,

        "payments_total": 0.0,
        "gross_total": 0.0,

        "vat_7": 0.0,
        "vat_19": 0.0,
        "netto_7": 0.0,
        "netto_19": 0.0,
        "vat_total": 0.0,
        "netto_total": 0.0,

        "receipts_closed": 0.0,

        # 03007 Fehlbon (Header nicht geschlossen)
        "fehlbon_count": 0.0,

        "returns_qty": 0.0,
        "returns_amount": 0.0,

        # Kassenbestand aus Z-Report (optional, falls Felder vorhanden)
        "kassen_soll": 0.0,   # Z-Report TURNOVER_EXPECTED EURO
        "wechselgeld": 0.0,   # Startbestand / Wechselgeld (B-Report)
        "bankgeld": 0.0,      # Entnahme Bankgeld
        "kassen_ist": 0.0,    # gezählter Bargeld-Istbestand
    })

    def group_key_from_header(h: Dict[str, Any]) -> Tuple[datetime, str, str]:
        businessday = (h.get("enterbusinessday") or "")[:10]
        tag_dt = datetime.strptime(businessday, "%Y-%m-%d")
        filiale = str(h.get("chainstoreid", "")).strip() or "0000"
        kasse = str(h.get("cashboxid", "")).strip().zfill(2)[:2]
        return (tag_dt, filiale, kasse)


    # -------------------------------------------------------------------
    # Validität eines Bons für den *Tagesbericht*
    #
    # In euren Soll-Zahlen (Z-Bericht) zählt nur, was auch wirklich
    # zahlungswirksam ist. In den Rohdaten gibt es aber "geschlossene" Bons,
    # bei denen (Netto+MwSt) != Zahlungen (z.B. Abbrüche/technische Belege).
    # Diese ziehen sonst 00350/00351/00400/00401/00650/56000 nach oben.
    #
    # Regel:
    #  - kein iscanceling
    #  - status CLOSED/CLOSE (oder leer kommt in manchen Installationen auch vor)
    #  - UND: Brutto (aus VAT) muss zur Zahlung (aus Payments) passen.
    # -------------------------------------------------------------------

    # Zahlungen & Brutto je Bon vorab aggregieren (für Balance-Check)
    paid_by_sid = defaultdict(float)
    for p in payments:
        sid = p.get("salerowid")
        if not sid:
            continue
        given = float(p.get("givenamount", 0) or 0)
        change = float(p.get("changeamount", 0) or 0)
        paid_by_sid[sid] += (given - change)

    gross_by_sid = defaultdict(float)
    for v in vats:
        sid = v.get("salerowid")
        if not sid:
            continue
        vatamount = float(v.get("vatamount", 0) or 0)
        nettoamount = float(v.get("nettoamount", 0) or 0)
        gross_by_sid[sid] += (nettoamount + vatamount)

    def is_valid_receipt(h: Dict[str, Any]) -> bool:
        """Nur Bons, die im Tagesbericht zählen sollen (zahlungswirksam & sauber)."""
        if bool(h.get("iscanceling")):
            return False
        status = str(h.get("salestatus", "")).upper().strip()
        if status not in ("CLOSED", "CLOSE", ""):
            return False

        sid = h.get("salerowid")
        if not sid:
            return False

        gross = float(gross_by_sid.get(sid, 0.0) or 0.0)
        paid = float(paid_by_sid.get(sid, 0.0) or 0.0)

        # Toleranz wegen Rundung
        return abs(gross - paid) <= 0.05


    # --- Bon-Umsatz pro salerowid aus POSJournalLine summieren (für 00660/00670) ---
    sale_total_by_sid = defaultdict(float)
    
    for l in lines:
        sid = l.get("salerowid")
        if not sid:
            continue
        if str(l.get("linetype", "")).upper() in ("SALE", "CSALE"):
            sale_total_by_sid[sid] += float(l.get("totalamount", 0) or 0)
    # --- Header counts (Kunde)
    for h in headers:
        sid = h.get("salerowid")
        if not sid:
            continue
   
        key = group_key_from_header(h)
   

        valid = is_valid_receipt(h)
        if valid:
            grp[key]["receipts_closed"] += 1.0
        else:
            # Fehlbon / nicht abgeschlossener Bon
            grp[key]["fehlbon_count"] += 1.0
            continue

        # --- 00660/00670: kompletter Umsatz ist außer Haus, Im Haus = 0 ---
        amount = sale_total_by_sid.get(sid, 0.0)
        grp[key]["takeaway_amount"] += amount
        if amount != 0:
            grp[key]["takeaway_count"] += 1.0
    
    ret_check = defaultdict(float)
    # --- Lines: sales/storno/discount/returns
    for l in lines:# --- Lines: sales/storno/discount/returns
        sid = l.get("salerowid")
        if not sid or sid not in header_by_sale:
            continue
    
        header = header_by_sale[sid]
        key = group_key_from_header(header)
    
        linetype = str(l.get("linetype", "")).upper()
        qty = float(l.get("quantity", 0) or 0)
        amount = float(l.get("totalamount", 0) or 0)
        is_cancel = bool(header.get("iscanceling"))
        saletype = str(header.get("saletype", "")).upper()

        # Retourenlogik:
        # Nur iscanceling-Bons oder expliziter RETURN-linetype zählen als Retouren.
        # SHIP/AMOR Bons sind interne Lieferungen/Abschreibungen – kein Umsatz, keine Retoure.
        # Negative Beträge auf gültigen SALE-Bons sind Rabatte/Pfand, KEINE Retouren.
        if is_cancel or linetype in ("RETURN", "RETUR", "RETURNS"):
            grp[key]["returns_qty"] += abs(qty) if qty else 1.0
            grp[key]["returns_amount"] += abs(amount)
            continue

        # SHIP/AMOR komplett überspringen (weder Umsatz noch Retoure)
        if saletype in ("SHIP", "AMOR", "PICK", "RSRV"):
            continue

        # Nur echte Verkäufe weiterverarbeiten (Steuer-/Umsatzbasis)
        if not is_valid_receipt(header):
            continue

        if linetype in ("SALE", "CSALE"):
            grp[key]["sales_qty"] += qty
            grp[key]["sales_amount"] += amount
    
            disc_amt = 0.0
            for f in [
                "persondiscountamount",
                "otherdiscountamount",
                "combidiscountamount",
                "itemleveldiscountamount",
                "combilinediscountamount"
            ]:
                disc_amt += float(l.get(f, 0) or 0)
    
            perc = 0.0
            for pf in [
                "otherdiscountpercent",
                "itemleveldiscountpercent",
                "persondiscountpercent"
            ]:
                perc = max(perc, float(l.get(pf, 0) or 0))
    
            if abs(disc_amt) > 0.0001 or perc > 0.0001:
                disc_value = -abs(disc_amt) if disc_amt != 0 else 0.0
                disc_qty = abs(qty) if qty else 1.0
    
                if perc >= 99.0:
                    grp[key]["disc_100_amount"] += disc_value
                    grp[key]["disc_100_qty"] += disc_qty
                elif 9.5 <= perc <= 10.5:
                    grp[key]["disc_10_amount"] += disc_value
                    grp[key]["disc_10_qty"] += disc_qty
                elif 4.5 <= perc <= 5.5:
                    grp[key]["disc_5_amount"] += disc_value
                    grp[key]["disc_5_qty"] += disc_qty
    
        elif linetype == "VOIDED":
            grp[key]["storno_amount"] += abs(amount)
            grp[key]["storno_count"] += 1.0
    
    # nach dem VAT-loop: extra zählen

    # --- Payments: bar/bank/credit/charge/ccd/anzahlung
    # Kreditkunde-Auswertung erfolgt heuristisch über paymentmediumcode/paymenttag.
    kredit_sids = set()  # salerowids, die mindestens eine Kreditkunden-Zahlungszeile haben
    for p in payments:
        sid = p.get("salerowid")
        if not sid or sid not in header_by_sale:
            continue
        header = header_by_sale[sid]
        if not is_valid_receipt(header):
            continue
        key = group_key_from_header(header)
    
        given = float(p.get("givenamount", 0) or 0)
        change = float(p.get("changeamount", 0) or 0)
        paid = given - change
        grp[key]["payments_total"] += paid
    
        medium = str(p.get("paymentmediumcode", "")).upper().strip()
        tag = str(p.get("paymenttag", "")).upper().strip()

        # 03501 Gutschein Einlösung (zusätzlich zur normalen Zahlungsart-Auswertung)
        if ("VOUCHER" in medium) or ("GUTSCHEIN" in medium) or ("VOUCHER" in tag) or ("GUTSCHEIN" in tag):
            grp[key]["voucher_paid"] += paid
            grp[key]["voucher_count"] += 1.0

        # Kreditkunde (01185/01201/01202/01301/01302) – Heuristik
        if (
            ("KREDIT" in medium and "KUNDE" in medium)
            or ("KREDIT" in tag and "KUNDE" in tag)
            or ("CREDIT" in medium and "CUSTOM" in medium)
            or ("CREDIT" in tag and "CUSTOM" in tag)
            or ("HOUSE" in medium and "ACCOUNT" in medium)
            or ("HOUSE" in tag and "ACCOUNT" in tag)
            or ("ACCOUNT" in medium and "CUSTOM" in medium)
            or ("ACCOUNT" in tag and "CUSTOM" in tag)
        ):
            grp[key]["kredit_paid"] += paid
            grp[key]["kredit_count"] += 1.0
            kredit_sids.add(sid)
    
        # Anzahlungs-Logik
        if "ANZAHLUNG" in medium or "ANZAHLUNG" in tag:
            if paid >= 0:
                grp[key]["anzahlung_plus_amt"] += paid
                grp[key]["anzahlung_plus_qty"] += 1.0
            else:
                grp[key]["anzahlung_minus_amt"] += paid
                grp[key]["anzahlung_minus_qty"] += 1.0
        elif medium == "EURO":
            grp[key]["bar_paid"] += paid
            grp[key]["bar_count"] += 1.0
            if change > 0:
                grp[key]["change_total"] += change
                grp[key]["change_count"] += 1.0
        elif medium in ("CARD", "EC", "EC-CASH", "CREDIT", "DEBIT") or medium.startswith("EC"):
            grp[key]["bank_paid"] += paid
            grp[key]["bank_count"] += 1.0
            grp[key]["credit_paid"] += paid
            grp[key]["credit_count"] += 1.0
        elif medium in ("CHARGE",):
            grp[key]["charge_paid"] += paid
            grp[key]["charge_count"] += 1.0
        elif medium == "CCD" or "CCD" in tag:
            grp[key]["ccd_paid"] += paid
            grp[key]["ccd_count"] += 1.0

    # --- VAT
    for v in vats:
        sid = v.get("salerowid")
        if not sid or sid not in header_by_sale:
            continue
        header = header_by_sale[sid]
        if not is_valid_receipt(header):
            continue
        key = group_key_from_header(header)
        vatpercent = float(v.get("vatpercent", 0) or 0)
        vatamount = float(v.get("vatamount", 0) or 0)
        nettoamount = float(v.get("nettoamount", 0) or 0)
        grp[key]["vat_total"] += vatamount
        grp[key]["netto_total"] += nettoamount

        # Kreditkunde: VAT/Netto pro Steuerklasse auf Basis der zugehörigen salerowid
        is_kredit = (sid in kredit_sids)
        if is_kredit:
            grp[key]["kredit_vat_total"] += vatamount
        if abs(vatpercent - 7.0) < 0.01:
            grp[key]["vat_7"] += vatamount
            grp[key]["netto_7"] += nettoamount
            if is_kredit:
                grp[key]["kredit_vat_7"] += vatamount
                grp[key]["kredit_netto_7"] += nettoamount
        elif abs(vatpercent - 19.0) < 0.01:
            grp[key]["vat_19"] += vatamount
            grp[key]["netto_19"] += nettoamount
            if is_kredit:
                grp[key]["kredit_vat_19"] += vatamount
                grp[key]["kredit_netto_19"] += nettoamount

        # 00450 MWST-SFT: alles, was nicht 7% oder 19% ist
        if abs(vatpercent - 7.0) >= 0.01 and abs(vatpercent - 19.0) >= 0.01:
            grp[key]["mwst_sft"] += vatamount

    # --- Output Generation
    now = datetime.now()
    abruf_datum = now.strftime("%d%m%Y")
    abruf_zeit = now.strftime("%H%M")
    out: List[Dict[str, Any]] = []

    def emit(tag_dt: datetime, filiale: str, kasse: str, code: str, menge: float, betrag: float):
        bez = MATCH_CODES.get(code, f"Code {code}")
        out.append({
            "Tag": tag_dt, "Filiale": filiale, "Kasse": kasse,
            "TransaktCode": _pad(code, 6), "TransaktBez": _pad(bez, 25),
            "VerkaufsMenge": float(menge), "Umsatzbetrag": float(betrag),
            "Datum": abruf_datum, "Zeit": abruf_zeit,
        })

    # --- ermit - loop
    for (tag_dt, filiale, kasse), a in grp.items():
        day_key = tag_dt.strftime("%Y-%m-%d")

        # Kassenwerte aus POSReport (Z- und B-Report)
        a["kassen_ist"]  = float(cash_ist_by_grp.get((day_key, filiale, kasse), 0.0) or 0.0)
        a["kassen_soll"] = float(kassen_soll_by_grp.get((day_key, filiale, kasse), 0.0) or 0.0)
        a["wechselgeld"] = float(wechselgeld_by_grp.get((day_key, filiale, kasse), 0.0) or 0.0)
        a["bankgeld"]    = float(bankgeld_by_grp.get((day_key, filiale, kasse), 0.0) or 0.0)
        a["bareinnahme_soll"] = float(bareinnahme_soll_by_grp.get((day_key, filiale, kasse), 0.0) or 0.0)
        a["kassen_diff"] = float(kassen_diff_by_grp.get((day_key, filiale, kasse), 0.0) or 0.0)

        
        # Arbeitszeit & Statistik
        netto_sekunden = arbeit_secs_by_grp.get((day_key, filiale, kasse), 0.0)
        netto_stunden_fuer_statistik = netto_sekunden / 3600.0
        
        kunde = a["receipts_closed"]
        
        # Berechnung: Kunde pro Stunde (Code 20020)
        kunde_pro_std = (kunde / netto_stunden_fuer_statistik) if netto_stunden_fuer_statistik > 0 else 0.0
        
        # Berechnung: Durchschnittlicher Umsatz pro Kunde (Code 20000)
        schnitt = (a["payments_total"] / kunde) if kunde > 0 else 0.0
        
        # CCD  schublade eintragen

        ccd_count = z_count_by_grp.get((day_key, filiale, kasse), 0.0)
        schublade_cnt = schublade_by_grp.get((day_key, filiale, kasse), 0.0)       
        
        # >>> BRUTTO zuerst berechnen
        gross_total = a["netto_total"] + a["vat_total"]
    
        # >>> RETOUREN daraus ableiten
        # >>> RETOUREN daraus ableiten
        returns_amount = a["returns_amount"]
        returns_qty = a["returns_qty"]

        # Falls Retouren laut Z-Abschlag dokumentiert sind, hat das Vorrang
        rz = returns_z_by_grp.get((day_key, filiale, kasse))
        if rz is not None:
            returns_qty = float(rz[0] or 0.0)
            returns_amount = float(rz[1] or 0.0)

        # Emit-Sektion   
        emit(tag_dt, filiale, kasse, "00203", a["disc_100_qty"], a["disc_100_amount"])
        emit(tag_dt, filiale, kasse, "00210", a["disc_5_qty"], a["disc_5_amount"])        #es kommt nur disc_500 und disc_100
        emit(tag_dt, filiale, kasse, "00211", a["disc_10_qty"], a["disc_10_amount"])

        emit(tag_dt, filiale, kasse, "00350", 0.0, a["netto_7"])
        emit(tag_dt, filiale, kasse, "00351", 0.0, a["netto_19"])
        emit(tag_dt, filiale, kasse, "00400", 0.0, a["vat_7"])
        emit(tag_dt, filiale, kasse, "00401", 0.0, a["vat_19"])
        emit(tag_dt, filiale, kasse, "00450", 0.0, a["mwst_sft"])
        emit(tag_dt, filiale, kasse, "00650", 0.0, gross_total)
        emit(tag_dt, filiale, kasse, "00660", a["takeaway_count"], a["takeaway_amount"])
        emit(tag_dt, filiale, kasse, "00670", a["instore_count"], a["instore_amount"])
        emit(tag_dt, filiale, kasse, "00700", 0.0, a["payments_total"])
        emit(tag_dt, filiale, kasse, "00850", 0.0, gross_total)        
        emit(tag_dt, filiale, kasse, "01000", a["storno_count"], a["storno_amount"])

        # Kreditkunde MWST/Netto
        emit(tag_dt, filiale, kasse, "01185", 0.0, a["kredit_vat_total"])
        emit(tag_dt, filiale, kasse, "01201", 0.0, a["kredit_netto_7"])
        emit(tag_dt, filiale, kasse, "01202", 0.0, a["kredit_netto_19"])
        emit(tag_dt, filiale, kasse, "01301", 0.0, a["kredit_vat_7"])
        emit(tag_dt, filiale, kasse, "01302", 0.0, a["kredit_vat_19"])
        emit(tag_dt, filiale, kasse, "02000", kunde, 0.0)
        emit(tag_dt, filiale, kasse, "02400", a["anzahlung_plus_qty"], a["anzahlung_plus_amt"])
        emit(tag_dt, filiale, kasse, "02500", a["anzahlung_minus_qty"], a["anzahlung_minus_amt"])
        emit(tag_dt, filiale, kasse, "03000", a["bar_count"], a["bar_paid"])
        emit(tag_dt, filiale, kasse, "03007", a["fehlbon_count"], 0.0)
        # 03016/03017/03100/03200/03250/22100 aus Z-Report-Logik
        emit(tag_dt, filiale, kasse, "03016", 0.0, a["wechselgeld"])
        emit(tag_dt, filiale, kasse, "03017", 0.0, -a["bankgeld"])

        kassen_soll = a["kassen_soll"]  # Z-Report TURNOVER_EXPECTED EURO
        kassen_ist = a["kassen_ist"]

        emit(tag_dt, filiale, kasse, "03100", 0.0, kassen_soll)
        emit(tag_dt, filiale, kasse, "03200", 0.0, kassen_soll)
        emit(tag_dt, filiale, kasse, "03250", 0.0, kassen_ist)
        # KASSEN-DIFFERENZ (22100) nach *Bon-Logik*:
        #   erwarteter Bestand = Wechselgeld(Start) - Bankgeld(Entnahme) + Barzahlung SOLL (TURNOVER_EXPECTED)
        #   Differenz          = Kassen-IST - erwarteter Bestand
        # Hintergrund: Auf dem Bon wird i.d.R. mit Barzahlung SOLL/IST gerechnet; dadurch wird die TURNOVER_DIFFERENCE
        # (z.B. 0,30€) in die Kassendifferenz einbezogen.
        bare_soll = float(a.get("bareinnahme_soll", 0.0) or 0.0)
        expected_cash = float(a.get("wechselgeld", 0.0) or 0.0) - float(a.get("bankgeld", 0.0) or 0.0) + bare_soll
        kdiff = float(kassen_ist) - expected_cash
        emit(tag_dt, filiale, kasse, "22100", 0.0, kdiff)
        # 03501 Gutschein
        emit(tag_dt, filiale, kasse, "03501", a["voucher_count"], a["voucher_paid"])
        emit(tag_dt, filiale, kasse, "04000", a["credit_count"], a["credit_paid"])
        emit(tag_dt, filiale, kasse, "04500", a["charge_count"], a["charge_paid"])
        emit(tag_dt, filiale, kasse, "06000", 0.0, a["netto_7"])
        emit(tag_dt, filiale, kasse, "06001", 0.0, a["netto_19"])
        emit(tag_dt, filiale, kasse, "08000", 0.0, a["netto_total"])
        
        # Statistik & Arbeitszeit (nur einmal ausgeben)
        emit(tag_dt, filiale, kasse, "09100", netto_sekunden, 0.0)
        emit(tag_dt, filiale, kasse, "20000", 0.0, schnitt)
        emit(tag_dt, filiale, kasse, "20020", 0.0, kunde_pro_std)
        
        # emit(tag_dt, filiale, kasse, "33101", returns_qty, returns_amount)
        emit(tag_dt, filiale, kasse, "56000", 0.0, a["vat_total"])
        # emit(tag_dt, filiale, kasse, "57000", 0.0, a["netto_total"])
        
        if a["sales_amount"] > 0 and netto_sekunden <= 0:
            common.LogBuch(f"Warnung: Filiale {filiale} Kasse {kasse} hat Umsatz ({a['sales_amount']:.2f}€), aber 0 Sek. Arbeitszeit!", "warnung")     
        # Plausibilitätsprüfung Kunde pro Stunde
        if kunde_pro_std > 200: # Beispielwert: Mehr als 200 Kunden/Std ist unrealistisch
            common.LogBuch(f"Plausibilitätsfehler: Filiale {filiale} Kasse {kasse} hat {kunde_pro_std:.2f} Kunden/Std.", "fehler")        

    return out


# ---------------------------------------------------------------------------
# DB: Schreiben (Key: Tag, Filiale, Kasse, TransaktBez)
# ---------------------------------------------------------------------------
def save_to_database(trans_rows: List[Dict[str, Any]]) -> bool:
    if not trans_rows:
        common.LogBuch("Transaktion: Keine Daten zum Speichern", "warnung")
        return False

    cursor = common.dboeffnen()
    conn = common.conn
    TABLE = "TabKakomTransaktion"

    # Korrigiertes Delete: Wir löschen basierend auf dem Primärschlüssel-Teil 'TransaktCode'
    # Damit ist es egal, ob sich der Text in 'TransaktBez' geändert hat.
    delete_sql = f"""
    DELETE FROM {TABLE}
    WHERE Tag = ?
      AND Filiale = ?
      AND Kasse = ?
      AND TransaktCode = ?
    """

    insert_sql = f"""
    INSERT INTO {TABLE} (
        Tag, Filiale, Kasse,
        TransaktCode, TransaktBez,
        VerkaufsMenge, Umsatzbetrag,
        Datum, Zeit
    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
    """

    processed = 0
    try:
        # Da wir jetzt alle Filialen verarbeiten, ist dieser Loop sicher:
        for r in trans_rows:
            # 1. Löschen mit dem stabilen Code
            cursor.execute(delete_sql, (
                r["Tag"], 
                r["Filiale"], 
                r["Kasse"], 
                r["TransaktCode"]
            ))
            # W Tabellenansicht in der Konsole
            tag_str = r["Tag"].strftime("%Y-%m-%d") if hasattr(r["Tag"], 'strftime') else str(r["Tag"])
            if DEBUG:
                print(f"{tag_str:<12} | {r['Filiale']:<5} | {r['Kasse']:<2} | {r['TransaktCode']:<6} | "
                              f"{r['TransaktBez']:<25} | {r['VerkaufsMenge']:>8.2f} | {r['Umsatzbetrag']:>10.2f}")                
            # 2. Neu einfügen
            cursor.execute(insert_sql, (
                r["Tag"], r["Filiale"], r["Kasse"],
                r["TransaktCode"], r["TransaktBez"],
                r["VerkaufsMenge"], r["Umsatzbetrag"],
                r["Datum"], r["Zeit"],
            ))
            processed += 1

        conn.commit()
        common.LogBuch(f"Transaktion: {processed} Datensätze in {TABLE} gespeichert", "")
        return True
    except Exception as e:
        if conn:
            conn.rollback()
        common.LogBuch(f"Transaktion: Fehler beim Speichern: {e}", "kritisch")
        return False
    finally:
        try:
            conn.close()
            common.LogBuch(f"Import abgeschlossen: {len(trans_rows)} Zeilen gespeichert.", "info")
        except Exception:
            pass
# ---------------------------------------------------------------------------
# Main: Abruf + Aufbau + Speichern
# ---------------------------------------------------------------------------
def transaktionsbericht(report_date: str) -> bool:
    common.LogBuch(f"Transaktionsbericht Start {report_date} Version {VERSION}", "")

    # 1) Header (nur Tag) - CHAINSTORE_ID entfernt
    date_filter = build_date_filter(report_date) 
    headers = fetch_api_data("posjournalheader", date_filter)
          
    if not headers:
        common.LogBuch(f"Keine POSJournalHeader für {report_date}", "warnung")
        return False

    salerowids = [h["salerowid"] for h in headers if h.get("salerowid")]

    # 3000er Codes (Bankgeld/Wechselgeld/Kassen-Ist etc.)
    # Hinweis: Ohne Z-Report stehen diese Werte in dieser Version noch nicht vollständig zur Verfügung.
    # Die Codes bleiben bestehen, die Berechnung wird später POSJournal-basiert ergänzt.
    from collections import defaultdict

    z_count_by_grp   = defaultdict(float)
    returns_z_by_grp = defaultdict(lambda: (0.0, 0.0))

    # Kassenwerte aus POSReportHeader/-Line
    wechselgeld_by_grp, cash_ist_by_grp, kassen_soll_by_grp, bankgeld_by_grp, bareinnahme_soll_by_grp, kassen_diff_by_grp = fetch_posreport_balances(report_date)
    personactions = fetch_personactions(report_date)
    if not personactions:
        common.LogBuch(f"Hinweis: Keine Personaldaten (Logins) für {report_date} gefunden.", "info")    
    arbeit_secs_by_grp = compute_nettoarbeitszeit_seconds(personactions)
    schublade_by_grp = compute_schublade_counts(personactions)

    # 2) Fehlende Daten abrufen
    common.LogBuch(f"Hole POSJournalLine für {len(salerowids)} Belege...", "info")
    lines = fetch_by_salerowids("posjournalline", salerowids)
    common.LogBuch(f"Hole POSJournalPayment für {len(salerowids)} Belege...", "info")
    payments = fetch_by_salerowids("posjournalpayment", salerowids)
    common.LogBuch(f"Hole POSJournalVAT für {len(salerowids)} Belege...", "info")
    vats = fetch_by_salerowids("posjournalvat", salerowids)

    # 3) Report bauen
    common.LogBuch(f"Baue Bericht mit {len(headers)} Headern, {len(lines)} Zeilen, {len(payments)} Zahlungen...", "info")
    rows = build_transaktions_report(
        headers=headers,
        lines=lines,
        payments=payments,
        vats=vats,
        arbeit_secs_by_grp=arbeit_secs_by_grp,
        z_count_by_grp=z_count_by_grp,
        schublade_by_grp=schublade_by_grp,
        cash_ist_by_grp=cash_ist_by_grp,
        kassen_soll_by_grp=kassen_soll_by_grp,
        wechselgeld_by_grp=wechselgeld_by_grp,
        bankgeld_by_grp=bankgeld_by_grp,
        bareinnahme_soll_by_grp=bareinnahme_soll_by_grp, 
        kassen_diff_by_grp=kassen_diff_by_grp,
        returns_z_by_grp=returns_z_by_grp
    )

    # 4) Speichern
    ok = save_to_database(rows)
    if ok:
        common.LogBuch("Transaktionsbericht erfolgreich", "")
    return ok
if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1:
        business_day = sys.argv[1]
    else:
        business_day = "2026-02-18"
    transaktionsbericht(business_day)

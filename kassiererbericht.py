#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Der Transaktionscode ist der KAKOM 5-stellige WIN Code
Durchsucht die API und erstellt einen vollständigen Kassiererbericht mit:
Erstellt vollständige Summendatensätze für TabKakomKassierer.

Pro Tag/Filiale/Kasse/Kassierer werden folgende Transaktionen erzeugt:
- 01000 STORNO in Regist.
- 50000 WECHSELGELD
- 05100 BANKGELD
- 03000 BAR
- 03100 KASSEN-SOLL (BARBESTAND)
- 03200 KASSEN-SOLL BAR/ SCHECK
- 02000 KUNDE (Gast-Anzahl)
- 00850 KEINE PROVISION
- 00650 GESAMTBESTELLUNG
- 00700 GESAMTZAHLUNG

speichert das Ergebnis in TabKakomKassierer

2025-12-07 Version 1.0 als fertig betrachtet
2026-01-28 BASE_URL usw kommen jetzt aus der .ini
2026-02-07 auf 5-stelligen Transaktionscode umgestellt V2.0
2026-02-25 V2.1 DebugSchalter eingebaut

"""

from datetime import datetime
from typing import List, Dict, Any
import requests
import urllib3
import common
import configparser

VERSION = "2.1"
DEBUG = False

# Deaktiviere SSL-Warnungen (nur für Entwicklung/Test)
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

# ============================================================================
# KONFIGURATION
# ============================================================================

# API-Konfiguration
BASE_URL = common.GetProfile("BASE_URL", "https://8e8304bb980c44fc81d127375b2b4955.samuelson.de:8033/BackPro_BC_25/api/samuelson/posdata/v1.0/companies(8c584516-3f2a-499f-946f-85b5497c7f64)")
# COMPANY_ID = common.GetProfile("COMPANY_ID", "8c584516-3f2a-499f-946f-85b5497c7f64")   # COMPANY_ID ist in der URL
USERNAME = common.GetProfile("USERNAME", "CHRISTOPHHATSCHER")
PASSWORD = common.GetProfile("PASSWORD", "KtFGz1RnVOehUymF8pI065jC7QgzRsJN3m4AHRq+yFw=")


# Filiale (optional, leer lassen für alle Filialen)
CHAINSTORE_ID = ""  # z.B. "9000" für eine bestimmte Filiale


# ============================================================================
# HILFSFUNKTIONEN FÜR API-ZUGRIFF
# ============================================================================

def fetch_api_data(endpoint: str, filter_query: str = "") -> List[Dict[str, Any]]:
    """Ruft Daten von der API ab."""
    url = f"{BASE_URL}/{endpoint}"

    if filter_query:
        url += f"?$filter={filter_query}"

    #print(f"🔗 Rufe Daten ab von: {endpoint}")
    #print(f"   URL: {url}")

    try:
        response = requests.get(
            url,
            auth=(USERNAME, PASSWORD),
            verify=False,
            timeout=30,
        )

        response.raise_for_status()
        data = response.json()

        records = data.get("value", [])
        if DEBUG:
            print(f"✅ {len(records)} Datensätze abgerufen")

        return records

    except requests.exceptions.RequestException as e:
        print(f"❌ Fehler beim Abrufen der Daten: {e}")
        common.LogBuch(f"    Fehler beim Abrufen der Daten: {e}", "kritisch")
        return []


def build_date_filter(report_date: str, chainstore_id: str = "") -> str:
    """Erstellt einen OData-Filter für genau einen Tag (enterbusinessday)."""
    filters = [f"enterbusinessday eq {report_date}"]

    if chainstore_id:
        filters.append(f"chainstoreid eq '{chainstore_id}'")

    return " and ".join(filters)


def fetch_lines_by_salerowids(salerowids: List[str]) -> List[Dict[str, Any]]:
    """Ruft POSJournalLine-Daten für bestimmte salerowids ab."""
    if not salerowids:
        return []

    print(f"\n🔗 Rufe Kassierer-Zeilen ab für {len(salerowids)} Verkäufe...")

    all_lines: List[Dict[str, Any]] = []

    try:
        chunk_size = 20
        for i in range(0, len(salerowids), chunk_size):
            chunk = salerowids[i : i + chunk_size]
            or_conditions = " or ".join([f"salerowid eq {saleid}" for saleid in chunk])
            filter_query = f"({or_conditions})"

            lines = fetch_api_data("posjournalline", filter_query)
            if lines:
                all_lines.extend(lines)

        if all_lines:
            print(f"✅ {len(all_lines)} Kassierer-Zeilen mit OR-Filter abgerufen")
            return all_lines
    except Exception as e:
        print(f"⚠️  OR-Filter nicht vollständig unterstützt, verwende Alternative: {e}")

    # Fallback: Alle Lines holen und in Python filtern
    print("🔗 Rufe alle POSJournalLine-Daten ab (Fallback)...")
    all_lines = fetch_api_data("posjournalline", "")

    if not all_lines:
        return []

    salerowid_set = set(salerowids)
    filtered_lines = [line for line in all_lines if line.get("salerowid") in salerowid_set]

    print(
        f"✅ {len(filtered_lines)} relevante Kassierer-Zeilen gefiltert (von {len(all_lines)} gesamt)"
    )

    return filtered_lines


def fetch_payments_by_salerowids(salerowids: List[str]) -> List[Dict[str, Any]]:
    """Ruft POSJournalPayment-Daten für bestimmte salerowids ab."""

    if not salerowids:
        return []

    print(f"\n🔗 Rufe Zahlungsdaten ab für {len(salerowids)} Verkäufe...")

    all_payments: List[Dict[str, Any]] = []

    try:
        chunk_size = 20
        for i in range(0, len(salerowids), chunk_size):
            chunk = salerowids[i : i + chunk_size]
            or_conditions = " or ".join([f"salerowid eq {saleid}" for saleid in chunk])
            filter_query = f"({or_conditions})"

            payments = fetch_api_data("posjournalpayment", filter_query)
            if payments:
                all_payments.extend(payments)

        if all_payments:
            print(f"✅ {len(all_payments)} Zahlungs-Datensätze mit OR-Filter abgerufen")
            return all_payments
    except Exception as e:
        print(f"⚠️  OR-Filter für Payments nicht vollständig unterstützt, verwende Alternative: {e}")

    print("🔗 Rufe alle POSJournalPayment-Daten ab (Fallback)...")
    all_payments = fetch_api_data("posjournalpayment", "")
    if not all_payments:
        return []

    salerowid_set = set(salerowids)
    filtered = [p for p in all_payments if p.get("salerowid") in salerowid_set]

    print(
        f"✅ {len(filtered)} relevante Zahlungs-Datensätze gefiltert (von {len(all_payments)} gesamt)"
    )

    return filtered


# ============================================================================
# DATENAUFBEREITUNG FÜR TabKakomKassierer (VOLLSTÄNDIG)
# ============================================================================
def load_transaktionscode_mapping(ini_path: str) -> Dict[str, str]:
    """
    Liest [TRANSAKTIONSCODE_MAPPING] aus der ini.
    Ergebnis: mapping['0071'] = '01000' (Beispiel)
    Regel: ini_key (5-stellig) = ini_value (beginnt mit 4-stelligem Code) | ...
    """
    cfg = configparser.ConfigParser(interpolation=None)
    read_ok = cfg.read(ini_path, encoding="utf-8")
    if not read_ok or "TRANSAKTIONSCODE_MAPPING" not in cfg:
        return {}

    m: Dict[str, str] = {}
    for code5, rhs in cfg["TRANSAKTIONSCODE_MAPPING"].items():
        # code5 kommt aus der ini als key
        code5 = str(code5).strip().zfill(5)

        # rhs z.B. "0071|STORNO..."
        code4 = str(rhs).split("|", 1)[0].strip()
        if not code4:
            continue
        code4 = code4.zfill(4)

        # 4-stellig -> 5-stellig
        m[code4] = code5

    return m


def build_kassierer_report(
    headers: List[Dict[str, Any]],
    lines: List[Dict[str, Any]],
    payments: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Erstellt vollständige Summendatensätze für TabKakomKassierer.

    Pro Tag/Filiale/Kasse/Kassierer werden folgende Transaktionen erzeugt:
    - 01000 STORNO in Regist.
    - 50000 WECHSELGELD
    - 05100 BANKGELD
    - 03000 BAR
    - 03100 KASSEN-SOLL (BARBESTAND)
    - 03200 KASSEN-SOLL BAR/ SCHECK
    - 02000 KUNDE (Gast-Anzahl)
    - 00850 KEINE PROVISION
    - 00650 GESAMTBESTELLUNG
    - 00700 GESAMTZAHLUNG
    """

    print("\n📊 Erzeuge vollständige Kassierer-Summendatensätze...")

    header_dict = {h["salerowid"]: h for h in headers if "salerowid" in h}

    # Abrufzeitpunkt (Datum/Zeit) einmal ermitteln
    now = datetime.now()
    abruf_datum_ttmmyyyy = now.strftime("%d%m%Y")  # z.B. 28032017
    abruf_zeit_hhmm = now.strftime("%H%M")  # z.B. 0030

    # Gruppenstruktur pro (Tag, Filiale, Kasse, Kassierer)
    groups: Dict[str, Dict[str, Any]] = {}

    def make_group_key(tag_dt, filiale, kasse, kassierer) -> str:
        return f"{tag_dt.isoformat()}|{filiale}|{kasse}|{kassierer}"

    # Schritt 1: Alle relevanten Header erfassen und Grunddaten der Gruppe anlegen
    for h in headers:
        salerowid = h.get("salerowid")
        if not salerowid:
            continue

        enter_business_day = h.get("enterbusinessday")
        if not enter_business_day:
            enter_datetime_str = h.get("enterdatetime") or ""
            if enter_datetime_str:
                try:
                    dt_iso = datetime.fromisoformat(enter_datetime_str.replace("Z", "+00:00"))
                    enter_business_day = dt_iso.strftime("%Y-%m-%d")
                except Exception:
                    continue

        try:
            tag_datetime = datetime.strptime(enter_business_day, "%Y-%m-%d")
        except (ValueError, TypeError) as e:
            common.LogBuch(f"Ungültiges enterdatetime-Format: ({e})","warnung")
            continue
        filiale = str(h.get("chainstoreid", "")).strip() or "0000"
        kasse = str(h.get("cashboxid", "")).strip()
        kasse = kasse.zfill(2)[:2]

        kassierer = str(h.get("employeeid", "")).strip()
        kassierer = kassierer.zfill(6)[:6]

        if not kassierer:
            continue

        key = make_group_key(tag_datetime, filiale, kasse, kassierer)
        if key not in groups:
            groups[key] = {
                "Tag": tag_datetime,
                "Filiale": filiale,
                "Kasse": kasse,
                "Kassierer": kassierer,
                "sale_ids": set(),
                "sales_amount": 0.0,
                "sales_quantity": 0.0,
                "storno_amount": 0.0,
                "storno_count": 0,
                "payments_total": 0.0,
                "payments_bar_total": 0.0,
                "payments_bank_total": 0.0,
                "change_total": 0.0,
            }

        groups[key]["sale_ids"].add(salerowid)

    # Index: salerowid -> Gruppen-Key
    saleid_to_groupkey: Dict[str, str] = {}
    for key, info in groups.items():
        for sid in info["sale_ids"]:
            saleid_to_groupkey[sid] = key

    # Schritt 2: Artikelumsätze und Stornos pro Gruppe aufsummieren
    for line in lines:
        salerowid = line.get("salerowid")
        if not salerowid:
            continue
        key = saleid_to_groupkey.get(salerowid)
        if not key:
            continue

        linetype = str(line.get("linetype", "")).upper()
        grp = groups[key]

        try:
            qty = float(line.get("quantity", 0) or 0)
        except (TypeError, ValueError):
            qty = 0.0

        try:
            amount = float(line.get("totalamount", 0) or 0)
        except (TypeError, ValueError):
            amount = 0.0

        # SALE = normale Verkaufszeilen
        if linetype == "SALE":
            grp["sales_quantity"] += qty
            grp["sales_amount"] += amount
        
        # VOIDED = Stornos
        elif linetype == "VOIDED":
            grp["storno_amount"] += abs(amount)  # Stornos als positiven Wert
            grp["storno_count"] += 1

    # Schritt 3: Zahlungen pro Gruppe aufsummieren
    for p in payments:
        salerowid = p.get("salerowid")
        if not salerowid:
            continue
        key = saleid_to_groupkey.get(salerowid)
        if not key:
            continue

        grp = groups[key]

        try:
            given = float(p.get("givenamount", 0) or 0)
        except (TypeError, ValueError):
            given = 0.0

        try:
            change = float(p.get("changeamount", 0) or 0)
        except (TypeError, ValueError):
            change = 0.0

        paid = given - change
        grp["payments_total"] += paid
        grp["change_total"] += change

        payment_medium = str(p.get("paymentmediumcode", "")).upper().strip()
        if payment_medium == "EURO":
            grp["payments_bar_total"] += paid
        elif payment_medium in ["CARD", "CREDIT", "DEBIT", "EC"]:
            grp["payments_bank_total"] += paid

    # Schritt 4: Aus den Gruppen vollständige Summenzeilen erzeugen
    report_rows: List[Dict[str, Any]] = []

    def pad(text: str, length: int) -> str:
        txt = (text or "")
        if len(txt) < length:
            txt = txt + " " * (length - len(txt))
        return txt[:length]

    for key, info in groups.items():
        tag_datetime = info["Tag"]
        filiale = info["Filiale"]
        kasse = info["Kasse"]
        kassierer = info["Kassierer"]

        sales_amount = info["sales_amount"]
        storno_amount = info["storno_amount"]
        storno_count = info["storno_count"]
        payments_total = info["payments_total"]
        payments_bar = info["payments_bar_total"]
        payments_bank = info["payments_bank_total"]
        change_total = info["change_total"]

        personal_nr = kassierer
        customer_count = len(info["sale_ids"])

        # Berechnung des Kassen-Soll (Barbestand)
        kassen_soll = payments_bar - change_total

        # 01000 (0071) STORNO in Regist.
        report_rows.append(
            {
                "Tag": tag_datetime,
                "Filiale": filiale,
                "Kasse": kasse,
                "Kassierer": kassierer,
                "TransaktionCode": "01000",
                "TransaktBez": pad("STORNO in Regist.", 38),
                "VerkaufsMenge": float(storno_count),
                "DM_UmsatzBetrag": None,
                "UmsatzBetrag": storno_amount,
                "PersonalNr": personal_nr,
                "Datum": abruf_datum_ttmmyyyy,
                "Zeit": abruf_zeit_hhmm,
                "Transaktion": None,
            }
        )

        # 05000 (0091) WECHSELGELD
        report_rows.append(
            {
                "Tag": tag_datetime,
                "Filiale": filiale,
                "Kasse": kasse,
                "Kassierer": kassierer,
                "TransaktionCode": "05000",
                "TransaktBez": pad("WECHSELGELD", 38),
                "VerkaufsMenge": 1.0 if change_total > 0 else 0.0,
                "DM_UmsatzBetrag": None,
                "UmsatzBetrag": change_total,
                "PersonalNr": personal_nr,
                "Datum": abruf_datum_ttmmyyyy,
                "Zeit": abruf_zeit_hhmm,
                "Transaktion": None,
            }
        )

        # 05100 (0093) BANKGELD (EC-Karte, Kreditkarte etc.)
        report_rows.append(
            {
                "Tag": tag_datetime,
                "Filiale": filiale,
                "Kasse": kasse,
                "Kassierer": kassierer,
                "TransaktionCode": "05100",
                "TransaktBez": pad("BANKGELD", 38),
                "VerkaufsMenge": 1.0 if payments_bank > 0 else 0.0,
                "DM_UmsatzBetrag": None,
                "UmsatzBetrag": payments_bank,
                "PersonalNr": personal_nr,
                "Datum": abruf_datum_ttmmyyyy,
                "Zeit": abruf_zeit_hhmm,
                "Transaktion": None,
            }
        )

        # 03000 (0111) BAR
        report_rows.append(
            {
                "Tag": tag_datetime,
                "Filiale": filiale,
                "Kasse": kasse,
                "Kassierer": kassierer,
                "TransaktionCode": "03000",
                "TransaktBez": pad("BAR", 38),
                "VerkaufsMenge": float(customer_count) if payments_bar > 0 else 0.0,
                "DM_UmsatzBetrag": None,
                "UmsatzBetrag": payments_bar,
                "PersonalNr": personal_nr,
                "Datum": abruf_datum_ttmmyyyy,
                "Zeit": abruf_zeit_hhmm,
                "Transaktion": None,
            }
        )

        # 03100 (0161) KASSEN-SOLL (BARBESTAND)
        report_rows.append(
            {
                "Tag": tag_datetime,
                "Filiale": filiale,
                "Kasse": kasse,
                "Kassierer": kassierer,
                "TransaktionCode": "03100",
                "TransaktBez": pad("KASSEN-SOLL (BARBESTAND)", 38),
                "VerkaufsMenge": 0.0,
                "DM_UmsatzBetrag": None,
                "UmsatzBetrag": kassen_soll,
                "PersonalNr": personal_nr,
                "Datum": abruf_datum_ttmmyyyy,
                "Zeit": abruf_zeit_hhmm,
                "Transaktion": None,
            }
        )

        # 03200 (0163) KASSEN-SOLL BAR/ SCHECK
        report_rows.append(
            {
                "Tag": tag_datetime,
                "Filiale": filiale,
                "Kasse": kasse,
                "Kassierer": kassierer,
                "TransaktionCode": "03200",
                "TransaktBez": pad("KASSEN-SOLL BAR/ SCHECK", 38),
                "VerkaufsMenge": 0.0,
                "DM_UmsatzBetrag": None,
                "UmsatzBetrag": kassen_soll,
                "PersonalNr": personal_nr,
                "Datum": abruf_datum_ttmmyyyy,
                "Zeit": abruf_zeit_hhmm,
                "Transaktion": None,
            }
        )

        # 02000 (0181) KUNDE (Gast-Anzahl)
        report_rows.append(
            {
                "Tag": tag_datetime,
                "Filiale": filiale,
                "Kasse": kasse,
                "Kassierer": kassierer,
                "TransaktionCode": "02000",
                "TransaktBez": pad("KUNDE", 38),
                "VerkaufsMenge": float(customer_count),
                "DM_UmsatzBetrag": None,
                "UmsatzBetrag": 0.0,
                "PersonalNr": personal_nr,
                "Datum": abruf_datum_ttmmyyyy,
                "Zeit": abruf_zeit_hhmm,
                "Transaktion": None,
            }
        )

        # 00850 (0182) KEINE PROVISION (Brutto-Umsatz inkl. Stornos)
        report_rows.append(
            {
                "Tag": tag_datetime,
                "Filiale": filiale,
                "Kasse": kasse,
                "Kassierer": kassierer,
                "TransaktionCode": "00850",
                "TransaktBez": pad("KEINE PROVISION", 38),
                "VerkaufsMenge": 0.0,
                "DM_UmsatzBetrag": None,
                "UmsatzBetrag": sales_amount + storno_amount,
                "PersonalNr": personal_nr,
                "Datum": abruf_datum_ttmmyyyy,
                "Zeit": abruf_zeit_hhmm,
                "Transaktion": None,
            }
        )

        # 00650 (0183) GESAMTBESTELLUNG (Summe Artikelumsätze ohne Stornos)
        report_rows.append(
            {
                "Tag": tag_datetime,
                "Filiale": filiale,
                "Kasse": kasse,
                "Kassierer": kassierer,
                "TransaktionCode": "00650",
                "TransaktBez": pad("GESAMTBESTELLUNG", 38),
                "VerkaufsMenge": 0.0,
                "DM_UmsatzBetrag": None,
                "UmsatzBetrag": sales_amount,
                "PersonalNr": personal_nr,
                "Datum": abruf_datum_ttmmyyyy,
                "Zeit": abruf_zeit_hhmm,
                "Transaktion": None,
            }
        )

        # 00700 (0184) GESAMTZAHLUNG (Summe aller Zahlungen)
        report_rows.append(
            {
                "Tag": tag_datetime,
                "Filiale": filiale,
                "Kasse": kasse,
                "Kassierer": kassierer,
                "TransaktionCode": "00700",
                "TransaktBez": pad("GESAMTZAHLUNG", 38),
                "VerkaufsMenge": 0.0,
                "DM_UmsatzBetrag": None,
                "UmsatzBetrag": payments_total,
                "PersonalNr": personal_nr,
                "Datum": abruf_datum_ttmmyyyy,
                "Zeit": abruf_zeit_hhmm,
                "Transaktion": None,
            }
        )

    print(f"✅ {len(report_rows)} vollständige Kassierer-Summendatensätze aufgebaut")
    return report_rows

# SCHREIBEN IN TabKakomKassierer
# ============================================================================

def save_to_database_kassierer(data: List[Dict[str, Any]]) -> None:
    """
    Speichert die Kassierer-Daten in TabKakomKassierer.
    Vorhandene Einträge mit gleichem Tag, Filiale, Kasse, Kassierer und Transaktionscode
    werden gelöscht und neu eingetragen.
    """

    if not data:
        print("⚠️  Keine Kassierer-Daten zum Speichern in der Datenbank")
        common.LogBuch("Keine Daten zum Speichern in TabKakomKassierer", "warnung")
        return

    conn = None
    try:
        common.LogBuch("Speichern der Daten in TabKakomKassierer gestartet", "")

        cursor = common.dboeffnen()
        conn = common.conn

        # SQL-Statement zum Einfügen der Daten
        insert_sql = """
        INSERT INTO TabKakomKassierer (
            Tag,
            Filiale,
            Kasse,
            Kassierer,
            TransaktionCode,
            TransaktBez,
            VerkaufsMenge,
            UmsatzBetrag,
            PersonalNr,
            Datum,
            Zeit
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """

        # SQL-Statement zum Löschen vorhandener Einträge
        delete_sql = """
        DELETE FROM TabKakomKassierer
        WHERE Tag = ?
          AND Filiale = ?
          AND Kasse = ?
          AND Kassierer = ?
          AND TransaktionCode = ?
        """

        # Zähler für die Anzahl der verarbeiteten Datensätze
        processed = 0
        # Verarbeite jeden Datensatz
        for item in data:
            # Lösche vorhandene Einträge mit den gleichen Schlüsseln
            cursor.execute(delete_sql, (
                item['Tag'],
                item['Filiale'],
                item['Kasse'],
                item['Kassierer'],
                item['TransaktionCode']
            ))

            # Füge den neuen Datensatz ein
            cursor.execute(insert_sql, (
                item['Tag'],
                item['Filiale'],
                item['Kasse'],
                item['Kassierer'],
                item['TransaktionCode'],
                item['TransaktBez'],
                item['VerkaufsMenge'],
                item['UmsatzBetrag'],
                item.get('PersonalNr'),
                item['Datum'],
                item['Zeit']
            ))
            
            processed += 1

        conn.commit()
        common.LogBuch(f"{processed} Kassierer-Datensätze erfolgreich in TabKakomKassierer aktualisiert", "")

    except Exception as e:
        print(f"❌ Fehler beim Schreiben in TabKakomKassierer: {e}")
        if conn:
            conn.rollback()
        common.LogBuch(
            f"    Fehler beim Schreiben in TabKakomKassierer: {e}","kritisch",)
        raise

    finally:
        if conn:
            conn.close()
            
            
def print_kassierer_table(data: List[Dict[str, Any]]) -> None:
    """Gibt die Kassierer-Daten als formatiere Tabelle auf der Konsole aus."""

    if not data:
        print("\n⚠️  Keine Daten zur Anzeige.")
        return
    print("\n📋 KASSIERER-REPORT (KONSOLENAUSGABE)")
    print("=" * 80)

    headers = [
            "Tag", "Filiale", "Kasse", "Kassierer", "Code",
            "Bezeichnung", "Menge", "Umsatz", "PersonalNr", "Datum", "Zeit"
        ]

    print(
            f"{headers[0]:<12} {headers[1]:<8} {headers[2]:<6} {headers[3]:<10} "
            f"{headers[4]:<6} {headers[5]:<40} "
            f"{headers[6]:>10} {headers[7]:>12} {headers[8]:<10} {headers[9]:<8} {headers[10]:<6}"
        )

    print("-" * 80)

    for row in data:
        print(
                f"{row['Tag'].strftime('%Y-%m-%d'):<12} "
                f"{row['Filiale']:<8} "
                f"{row['Kasse']:<6} "
                f"{row['Kassierer']:<10} "
                f"{row['TransaktionCode']:<6} "
                f"{row['TransaktBez']:<40} "
                f"{row['VerkaufsMenge']:>10.2f} "
                f"{row['UmsatzBetrag']:>12.2f} "
                f"{row['PersonalNr']:<10} "
                f"{row['Datum']:<8} "
                f"{row['Zeit']:<6}"
        )

    print("=" * 80)


# ============================================================================
# HAUPTPROGRAMM
# ============================================================================


def kassiererbericht(report_date):    # str) -> None:
    common.LogBuch(
        f"Start Import für Datum {report_date}, Version: {VERSION}","")

    # Filter für genau dieses Datum
    date_filter = build_date_filter(report_date, CHAINSTORE_ID)

    # POSJournalHeader holen
    headers = fetch_api_data("posjournalheader", date_filter)
    if not headers:
        print("\n❌ Keine Header-Daten gefunden. Bitte Konfiguration prüfen.")
        common.LogBuch(f"    Keine POSJournalHeader-Daten für {report_date} gefunden","warnung")
        return False

    salerowids = [h["salerowid"] for h in headers if "salerowid" in h]
    print(f"\n📋 {len(salerowids)} Verkäufe gefunden")

    lines = fetch_lines_by_salerowids(salerowids)
    if not lines:
        print("\n❌ Keine Kassierer-Zeilen gefunden.")
        common.LogBuch(
            f"Keine POSJournalLine-Daten für {report_date} gefunden","warnung")
        return False

    payments = fetch_payments_by_salerowids(salerowids)

    report_data = build_kassierer_report(headers, lines, payments)
    if not report_data:
        print("\n❌ Keine Daten zum Schreiben in TabKakomKassierer.")
        common.LogBuch(
            f"Keine aufbereiteten Daten für {report_date}","warnung")
        return False
    """
    # ini-Pfad: anpassen, je nachdem wie common deine ini findet
    ini_path = os.path.join(os.path.dirname(__file__), "samuelson2sql.ini")
    
    trans_map = load_transaktionscode_mapping(ini_path)
    
    for row in report_data:
        code4 = str(row.get("TransaktionCode", "")).strip().zfill(4)        # es wird nur der Code gemapt, weil in der .ini andere Bezeichnungen 
        code5 = trans_map.get(code4)
    
        if code5:
            row["TransaktionCode"] = code5
        else:
            # falls nicht gemappt: entweder warnen oder zfill(5)
            # row["TransaktionCode"] = code4.zfill(5)
            common.LogBuch(f"Kein Mapping für TransaktionCode={code4} in [TRANSAKTIONSCODE_MAPPING]", "warnung")
        """
    try:
        if DEBUG:
            print_kassierer_table(report_data)
        save_to_database_kassierer(report_data)
    except Exception as e:
        print(f"⚠️  Fehler beim Speichern in TabKakomKassierer: {e}")
        return False

    common.LogBuch("Kassiererdaten erfolgreich erstellt und gespeichert", "")
    return True


if __name__ == "__main__":
    # Beispiel: festes Datum kann bei Bedarf durch Übergabeparameter ersetzt werden
    report_date = "2026-01-07"
    kassiererbericht(report_date)
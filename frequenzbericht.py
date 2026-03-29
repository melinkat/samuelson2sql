"""
Frequenbericht

Daten aus diesem Frequenzbericht werden hinzugefügt.
Falls für dasselbe Intervall bereits Einträge vorhanden sind, werden diese vor dem Insert gezielt gelöscht.
2026-01-16 Version 1.1   Zur Begutachtung vorgestellt
"""


import requests
from datetime import datetime, timedelta
from collections import defaultdict
import urllib3
import common

VERSION = "1.0"

# Deaktiviere SSL-Warnungen (nur für Entwicklung/Test)
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)


# API-Konfiguration
#BASE_URL = "https://8e8304bb980c44fc81d127375b2b4955.samuelson.de:8033/BackPro_BC_25/api/samuelson/posdata/v1.0"
#COMPANY_ID = "8c584516-3f2a-499f-946f-85b5497c7f64"
#USERNAME = "CHRISTOPHHATSCHER"
#PASSWORD = "KtFGz1RnVOehUymF8pI065jC7QgzRsJN3m4AHRq+yFw="

# API-Konfiguration aus INI-Datei
BASE_URL = common.GetProfile("BASE_URL", "https://8e8304bb980c44fc81d127375b2b4955.samuelson.de:8033/BackPro_BC_25/api/samuelson/posdata/v1.0")
COMPANY_ID = common.GetProfile("COMPANY_ID", "8c584516-3f2a-499f-946f-85b5497c7f64")
USERNAME = common.GetProfile("USERNAME", "CHRISTOPHHATSCHER")
PASSWORD = common.GetProfile("PASSWORD", "KtFGz1RnVOehUymF8pI065jC7QgzRsJN3m4AHRq+yFw=")

# Filiale (optional, leer lassen für alle Filialen)
CHAINSTORE_ID = ""  # Leer lassen "" für alle Filialen


def fetch_api_data(endpoint, filter_query=""):
    """
    Ruft Daten von der API ab
    
    Args:
        endpoint: API-Endpunkt (z.B. "posjournalheader")
        filter_query: OData-Filter (z.B. "enterbusinessday eq 2025-09-11")
    
    Returns:
        Liste der Datensätze
    """
    url = f"{BASE_URL}/{endpoint}"
    
    if filter_query:
        url += f"?$filter={filter_query}"
    
    print(f"🔗 Rufe Daten ab von: {endpoint}")
   # print(f"   URL: {url}")
    
    try:
        response = requests.get(
            url,
            auth=(USERNAME, PASSWORD),
            verify=False,  # SSL-Verifizierung deaktiviert (nur für Test)
            timeout=30
        )
        
        response.raise_for_status()
        data = response.json()
        
        records = data.get("value", [])
        # print(f"✅ {len(records)} Datensätze abgerufen")
        common.LogBuch(f"{len(records)} Datensätze abgerufen","")
        
        return records
        
    except requests.exceptions.RequestException as e:
        print(f"❌ Fehler beim Abrufen der Daten: {e}")
        return []

def build_date_filter(start_date, end_date, chainstore_id=""):
    """
    Erstellt einen OData-Filter für den Zeitraum
    
    Args:
        start_date: Startdatum (YYYY-MM-DD)
        end_date: Enddatum (YYYY-MM-DD)
        chainstore_id: Optional - Filiale
    
    Returns:
        OData-Filter-String
    """
    filters = []
    
    # Datumsfilter
    if start_date == end_date:
        filters.append(f"enterbusinessday eq {start_date}")
    else:
        filters.append(f"enterbusinessday ge {start_date} and enterbusinessday le {end_date}")
    
    # Filialen-Filter
    if chainstore_id:
        filters.append(f"chainstoreid eq '{chainstore_id}'")
    
    return " and ".join(filters)

def aggregate_sales_data(headers, lines):
    """
    Aggregiert Verkaufsdaten nach 30-Minuten-Intervallen
    
    Args:
        headers: Liste der POSJournalHeader-Datensätze
        lines: Liste der POSJournalLine-Datensätze
    
    Returns:
        Aggregierte Daten als Dictionary
    """
    print("\n📊 Aggregiere Verkaufsdaten...")
    
    # Erstelle ein Dictionary für schnellen Zugriff auf Header
    header_dict = {h["salerowid"]: h for h in headers}
    
    # Dictionary: (chainstore_id, cashbox_id, rounded_time) -> {'quantity': sum, 'amount': sum}
    frequency_report = defaultdict(lambda: {'quantity': 0, 'amount': 0})
    
    for line in lines:
        # Überspringe Zeilen, die keine Verkäufe sind
        if line.get("linetype") != "SALE":
            continue
        
        # Überspringe stornierte Zeilen
        if line.get("iscanceling", False):
            continue
        
        salerowid = line["salerowid"]
        header = header_dict.get(salerowid)
        
        if not header:
            continue
        
        quantity = line.get("quantity", 0)
        total_amount = line.get("totalamount", 0)
        chainstore_id = header["chainstoreid"]
        cashbox_id = str(header["cashboxid"]).zfill(2)  # Ensure 2-digit cashbox ID with leading zeros
        
        # Parse und runde die Zeit auf 30 Minuten
        enter_datetime_str = line["enterdatetime"]
        enter_datetime = datetime.fromisoformat(enter_datetime_str.replace("Z", "+00:00"))
        
        # Runde auf 30 Minuten
        rounded_time = enter_datetime.replace(second=0, microsecond=0)
        rounded_time -= timedelta(minutes=rounded_time.minute % 30)
        
        key = (chainstore_id, cashbox_id, rounded_time)
        frequency_report[key]['quantity'] += quantity
        frequency_report[key]['amount'] += total_amount
    
    print(f"✅ {len(frequency_report)} Zeitintervalle gefunden")
    
    return frequency_report


def fetch_lines_by_salerowids(salerowids):
    """
    Ruft POSJournalLine-Daten für bestimmte salerowids ab

    Args:
        salerowids: Liste von salerowid-Werten

    Returns:
        Liste der POSJournalLine-Datensätze
    """
    if not salerowids:
        return []

    print(f"\n🔗 Rufe Verkaufszeilen ab für {len(salerowids)} Verkäufe...")

    # Wir können keinen OData-'in'-Filter verwenden, daher:
    # alle Lines laden und in Python nach salerowid filtern
    print("🔗 Rufe alle Verkaufszeilen ab (ohne Filter)...")
    all_lines = fetch_api_data("posjournalline", "")

    if not all_lines:
        return []

    salerowid_set = set(salerowids)
    filtered_lines = [line for line in all_lines if line.get("salerowid") in salerowid_set]

    print(f"✅ {len(filtered_lines)} relevante Verkaufszeilen gefiltert (von {len(all_lines)} gesamt)")

    return filtered_lines


def write_frequency_to_sql(frequency_report):
    """
    Schreibt die aggregierten Daten in die Tabelle TabKakomFrequenz.
    """
    common.LogBuch("Frequenzdaten werden in TabKakomFrequenz geschrieben...", "")

    cursor = common.dboeffnen()
    conn = common.conn  # wird in dboeffnen global gesetzt

    tabelle = "TabKakomFrequenz"

    sorted_keys = sorted(frequency_report.keys(), key=lambda x: x[2])

    # Für jedes Zeitintervall ggf. vorhandenen Datensatz mit gleichem Schlüssel löschen
    for (chainstore_id, cashbox_id, time_slot) in sorted_keys:
        data = frequency_report[(chainstore_id, cashbox_id, time_slot)]

        # Tag: Datum mit Uhrzeit 00:00:00
        tag_dt = time_slot.date()
        tag_datetime = datetime.combine(tag_dt, datetime.min.time())

        # Datum: DDMMYYYY
        datum_str = tag_dt.strftime("%d%m%Y")

        # VonZeit / BisZeit: HH:MM:SS (Sekunden = 00)
        von_zeit = time_slot.strftime("%H:%M:%S")
        bis_zeit_dt = time_slot + timedelta(minutes=29)
        bis_zeit = bis_zeit_dt.strftime("%H:%M:%S")

        # Zeit: Erfassungszeit HHMM aus dem Startzeitpunkt
        zeit_str = time_slot.strftime("%H%M")

        verkaufsmenge = data["quantity"]
        umsatzbetrag = round(data["amount"], 2)

        # 1) Vorhandenen Datensatz mit gleichem Primärschlüssel löschen
        delete_sql = (f"DELETE FROM {tabelle} "
            "WHERE Tag = ? AND Filiale = ? AND Kasse = ? AND VonZeit = ?")
        cursor.execute(delete_sql, (tag_datetime, chainstore_id, cashbox_id, von_zeit))

        # 2) Neuen Datensatz einfügen
        insert_sql = (f"INSERT INTO {tabelle} "
            "(Tag, Filiale, Kasse, VonZeit, BisZeit, Verkaufsmenge, Umsatzbetrag, Datum, Zeit) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)")

        werte = (
            tag_datetime,      # Tag (datetime 00:00:00)
            chainstore_id,     # Filiale (nchar(4))
            cashbox_id,        # Kasse (nchar(2))
            von_zeit,          # VonZeit (nchar(8))
            bis_zeit,          # BisZeit (nchar(8))
            verkaufsmenge,     # Verkaufsmenge (numeric)
            umsatzbetrag,      # Umsatzbetrag (money)
            datum_str,         # Datum (nchar(8), DDMMYYYY)
            zeit_str           # Zeit (nchar(4), "0030")
        )

        cursor.execute(insert_sql, werte)

    conn.commit()
    common.LogBuch(f"{len(sorted_keys)} Datensätze in TabKakomFrequenz eingetragen", "")
        
# ============================================================================
# HAUPTPROGRAMM
# ============================================================================

def frequenzbericht(datum):
    print(f"FREQUENZBERICHT  Version: {VERSION}")
    common.LogBuch(f"Frequenzbericht: Start Import für Datum: {datum} Version {VERSION}", "")

    # Da nur ein Tag gewünscht ist, verwenden wir datum als Start- und Enddatum
    start_date = datum
    end_date = datum

    # Erstelle Filter für genau diesen einen Tag
    date_filter = build_date_filter(start_date, end_date, CHAINSTORE_ID)
    
    # Rufe POSJournalHeader ab
    headers = fetch_api_data("posjournalheader", date_filter)
    
    if not headers:
        print("\n❌ Keine Header-Daten gefunden. Bitte Konfiguration prüfen.")
        return False
    
    # Extrahiere alle salerowids
    salerowids = [h["salerowid"] for h in headers]
    print(f"\n📋 {len(salerowids)} Verkäufe gefunden")
    
    lines = fetch_lines_by_salerowids(salerowids)
    
    if not lines:
        print("\n❌ Keine Verkaufszeilen gefunden.")
        return False
    
    # Aggregiere die Daten
    frequency_report = aggregate_sales_data(headers, lines)
    
    if not frequency_report:
        print("\n❌ Keine Daten zum Aggregieren gefunden.")
        common.LogBuch(f"Keine Daten zum Aggregieren gefunden.","warnung")
        return False
    
    write_frequency_to_sql(frequency_report)
    
    #print("✅ FREQUENZBERICHT ERFOLGREICH ERSTELLT!")
    return True

if __name__ == "__main__":
    # Testdatum für einen einzelnen Tag
    test_datum = "2026-01-07"  # hier beliebiges Testdatum im Format YYYY-MM-DD eintragen
    frequenzbericht(test_datum)


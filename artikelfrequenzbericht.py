"""
Artikelfrequenzbericht

2026-01-28  Fertige Version
"""

import requests
from datetime import datetime, timedelta
from collections import defaultdict
import urllib3
import common

VERSION = "1.0"
DEBUG = False

# Deaktiviere SSL-Warnungen (nur für Entwicklung/Test)
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

# ============================================================================
# KONFIGURATION
# ============================================================================

# API-Konfiguration aus INI-Datei
BASE_URL = common.GetProfile("BASE_URL", "https://8e8304bb980c44fc81d127375b2b4955.samuelson.de:8033/BackPro_BC_25/api/samuelson/posdata/v1.0")
COMPANY_ID = common.GetProfile("COMPANY_ID", "8c584516-3f2a-499f-946f-85b5497c7f64")
USERNAME = common.GetProfile("USERNAME", "CHRISTOPHHATSCHER")
PASSWORD = common.GetProfile("PASSWORD", "KtFGz1RnVOehUymF8pI065jC7QgzRsJN3m4AHRq+yFw=")

#BASE_URL = "https://8e8304bb980c44fc81d127375b2b4955.samuelson.de:8033/BackPro_BC_25/api/samuelson/posdata/v1.0"
#COMPANY_ID = "8c584516-3f2a-499f-946f-85b5497c7f64"

# Authentifizierung (Basic Auth)
#USERNAME = "CHRISTOPHHATSCHER"
#PASSWORD = "KtFGz1RnVOehUymF8pI065jC7QgzRsJN3m4AHRq+yFw="


# Filiale (optional, leer lassen für alle Filialen)
CHAINSTORE_ID = ""  # Leer lassen "" für alle Filialen


# ============================================================================
# FUNKTIONEN
# ============================================================================

def fetch_api_data(endpoint, filter_query=""):
    """
    Ruft Daten von der API ab
    
    Args:
        endpoint: API-Endpunkt (z.B. "posjournalheader")
        filter_query: OData-Filter (z.B. "enterbusinessday eq 2025-09-11")
    
    Returns:
        Liste der Datensätze
    """
    url = f"{BASE_URL}/{endpoint}"     #original
#    url = "https://8e8304bb980c44fc81d127375b2b4955.samuelson.de:8033/BackPro_BC_25/api/samuelson/posdata/v1.0/companies(8c584516-3f2a-499f-946f-85b5497c7f64)"

    if filter_query:
        url += f"?$filter={filter_query}"
    
    #print(f"🔗 Rufe Daten ab von: {endpoint}  {url}")
    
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
        
        return records
        
    except requests.exceptions.RequestException as e:
        print(f"❌ Fehler beim Abrufen der Daten: {e}")
        return []

def build_date_filter(start_date, end_date, chainstore_id=""):
    """Erstellt einen OData-Filter **nur für einen einzelnen Tag**.

    Der Artikelfrequenzbericht soll grundsätzlich tagesbezogen laufen,
    deshalb wird immer ein Filter der Form
        enterbusinessday eq <start_date>
    erzeugt. Der Parameter ``end_date`` wird ignoriert.

    Args:
        start_date: Berichtstag (YYYY-MM-DD)
        end_date:  (wird ignoriert)
        chainstore_id: Optional - Filiale

    Returns:
        OData-Filter-String
    """
    filters = []

    # Immer nur ein konkreter Tag
    filters.append(f"enterbusinessday eq {start_date}")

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
    
    # Aggregiere die Verkaufsdaten
    frequency_report = defaultdict(lambda: defaultdict(float))
    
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
        
        # Extrahiere relevante Informationen
        item_id = line["itemid"]
        item_name = line["itemname"]
        quantity = line["quantity"]
        chainstore_id = header["chainstoreid"]
        cashbox_id = header["cashboxid"]
        
        # Parse und runde die Zeit auf 30 Minuten
        enter_datetime_str = line["enterdatetime"]
        enter_datetime = datetime.fromisoformat(enter_datetime_str.replace("Z", "+00:00"))
        
        # Runde auf 30 Minuten
        rounded_time = enter_datetime.replace(second=0, microsecond=0)
        rounded_time -= timedelta(minutes=rounded_time.minute % 30)
        
        # Aggregiere die Menge
        key = (chainstore_id, cashbox_id, rounded_time)
        item_key = (item_id, item_name)
        frequency_report[key][item_key] += quantity
    
    print(f"✅ {len(frequency_report)} Zeitintervalle gefunden")
    
    return frequency_report

def build_report_data(frequency_report):
    """
    Baut die Report-Datenliste aus den aggregierten Daten (ohne CSV zu schreiben).
    Returns:
        Liste von Dicts (DB-kompatibel)
    """
    # print("\n🧾 Erzeuge Report-Daten (ohne CSV)...")

    output_data = []

    # Sortiere nach Zeit
    sorted_keys = sorted(frequency_report.keys(), key=lambda x: x[2])

    for (chainstore_id, cashbox_id, time_slot) in sorted_keys:
        items_in_period = frequency_report[(chainstore_id, cashbox_id, time_slot)]

        date_str = time_slot.strftime('%Y-%m-%d')
        von_zeit = time_slot.strftime('%H:%M')
        bis_zeit = (time_slot + timedelta(minutes=29, seconds=59)).strftime('%H:%M')

        for (item_id, item_name), quantity in items_in_period.items():
            output_data.append({
                'Datum': date_str,
                'Filiale': str(chainstore_id),
                'Kasse': str(cashbox_id),
                'VonZeit': von_zeit,
                'BisZeit': bis_zeit,
                'Artikelnummer': item_id,
                'Artikelbezeichnung': item_name,
                'Verkaufsmenge': quantity
            })

    print(f"✅ {len(output_data)} Zeilen für DB erzeugt")

    # Statistiken
    total_quantity = sum(row['Verkaufsmenge'] for row in output_data)
    unique_items = len(set((row['Artikelnummer'], row['Artikelbezeichnung']) for row in output_data))
    print(f"\n📈 Statistiken:")
    print(f"   Gesamtverkaufsmenge: {total_quantity}")
    print(f"   Verschiedene Artikel: {unique_items}")
    print(f"   Zeitintervalle: {len(set((row['Datum'], row['VonZeit']) for row in output_data))}")

    return output_data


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
    
    all_lines = []
    
    # Option 1: Versuche mit mehreren OR-Bedingungen (falls unterstützt)
    try:
        # Erstelle einen Filter mit mehreren OR-Bedingungen
        # Format: (salerowid eq 'id1' or salerowid eq 'id2' or ...)
        if len(salerowids) > 0:
            # Teile die IDs in kleinere Gruppen auf, um die URL-Länge zu begrenzen
            chunk_size = 20  # Reduzierte Chunk-Größe für sicherere Verarbeitung
            all_lines = []
            
            for i in range(0, len(salerowids), chunk_size):
                chunk = salerowids[i:i + chunk_size]
                # Verwende die GUIDs direkt ohne zusätzliche Anführungszeichen
                or_conditions = " or ".join([f"salerowid eq {saleid}" for saleid in chunk])
                filter_query = f"({or_conditions})"
                
                lines = fetch_api_data("posjournalline", filter_query)
                if lines:
                    all_lines.extend(lines)
            
            if all_lines:
                print(f"✅ {len(all_lines)} Verkaufszeilen mit OR-Filter abgerufen")
                return all_lines
    except Exception as e:
        print(f"⚠️  OR-Filter nicht vollständig unterstützt, verwende Alternative: {e}")
    
    # Option 2: Rufe alle Lines ab und filtere in Python
    print("🔗 Rufe alle Verkaufszeilen ab (ohne Filter)...")
    all_lines = fetch_api_data("posjournalline", "")
    
    if not all_lines:
        return []
    
    # Filtere die Lines nach den gewünschten salerowids
    salerowid_set = set(salerowids)
    filtered_lines = [line for line in all_lines if line.get("salerowid") in salerowid_set]
    
    print(f"✅ {len(filtered_lines)} relevante Verkaufszeilen gefiltert (von {len(all_lines)} gesamt)")
    
    return filtered_lines

    
def save_to_database(data):
    """
    Speichert die Daten in der SQL Server Datenbank
    
    Args:
        data: Liste von Dictionaries mit den zu speichernden Daten
    """
    if not data:
        print("⚠️  Keine Daten zum Speichern in der Datenbank")
        common.LogBuch("Keine Daten zum Speichern in der Datenbank", "warnung")
        return
    
    conn = None
    try:
        common.LogBuch("Speichern der Daten in TabKakomArtikelFrequenz gestartet", "")

        # Verbindung zur Datenbank über common herstellen
        cursor = common.dboeffnen()
        conn = common.conn  # wird in dboeffnen global gesetzt

        # Kein MERGE mehr: wir arbeiten explizit nach dem Schlüssel
        # (Tag, Filiale, Kasse, Artikelnummer).
        # Für jeden Datensatz werden vorhandene Einträge mit diesem
        # Schlüssel gelöscht und anschließend neu eingefügt.

        insert_sql = """
        INSERT INTO TabKakomArtikelFrequenz
            (Tag, Filiale, Kasse, Artikelnummer, Artikelbezeichnung,
             VonZeit, BisZeit, Verkaufsmenge, Datum, Zeit)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
        """

        delete_sql = """
        DELETE FROM TabKakomArtikelFrequenz
        WHERE Tag = ? AND Filiale = ? AND Kasse = ? AND Artikelnummer = ? AND VonZeit = ?
        """
        
        # Daten für den Batch-Insert vorbereiten
        params = []
        for row in data:
            # Konvertiere das Verkaufsdatum in ein datetime für das Feld Tag
            tag = datetime.strptime(row['Datum'], '%Y-%m-%d')
            
            # Aktuelles Abrufdatum und -zeit
            now = datetime.now()
            zeit = now.strftime("%H%M")  # Zeitfeld HHMM
            
            # Datum (Datum_ttmm) soll das Abrufdatum enthalten, nicht das Verkaufsdatum
            abrufdatum = now.date()
            datum_ttmmyyyy = abrufdatum.strftime('%d%m%Y')
            
            artikelnummer = str(row['Artikelnummer']).strip().zfill(5)
            kasse = str(row['Kasse']).strip().zfill(2)


            params.append((
                tag,  # Tag (datetime)
                row['Filiale'].strip(),  # Filiale (nchar(4))
                kasse,    # Kasse (nchar(2))
                artikelnummer,  # Artikelnummer immer 5-stellig (nchar(5))
                (row['Artikelbezeichnung'] or '').strip()[:32],  # Artikelbezeichnung (nchar(32))
                row['VonZeit'],  # VonZeit (nchar(8))
                row['BisZeit'],  # BisZeit (nchar(8))
                float(row['Verkaufsmenge']),  # Verkaufsmenge (numeric)
                datum_ttmmyyyy,  # Datum als ttmmyyyy (nchar(8))
                zeit  # Zeit als HHMM (nchar(4))
            ))

        # Debug-Ausgabe: exakt die Werte, die in die DB geschrieben werden
        if DEBUG:
            print_artikelfrequenz_table(params)
        
        # Führe die Lösch- und Insert-Operationen durch
        inserted_count = 0

        for param in params:
            try:
                tag, filiale, kasse, artikelnummer, _, vonzeit, *_ = param

                # Vorhandene Einträge mit gleichem Schlüssel entfernen
                cursor.execute(delete_sql, (tag, filiale, kasse, artikelnummer, vonzeit))

                # Neu einfügen
                cursor.execute(insert_sql, param)
                inserted_count += 1
            except Exception as e:
                print(f"⚠️  Fehler bei Datensatz {param[:5]}: {e}")
                conn.rollback()
                raise

        conn.commit()
        msg = f"Artikelfrequenz: {inserted_count} Datensätze neu geschrieben (Delete+Insert)"
        print("✅ " + msg)
        common.LogBuch(msg, "")
        
    except Exception as e:
        print(f"❌ Fehler beim Schreiben in die Datenbank: {e}")
        if conn:
            conn.rollback()
        common.LogBuch(f"Artikelfrequenz: Fehler beim Schreiben in die Datenbank: {e}", "kritisch")
        raise  # Wirft die Exception erneut, damit der Aufrufer darauf reagieren kann
        
    finally:
        # Verbindung schließen, falls geöffnet
        if conn:
            conn.close()

def print_artikelfrequenz_table(params):
    """Gibt exakt die in die DB geschriebenen Artikel-Frequenz-Daten als Tabelle aus"""

    if not params:
        print("\n⚠️ Keine Daten zur Anzeige.")
        return

    print("\n📋 ARTIKELFREQUENZ – DB-SCHREIBWERTE (KONSOLENAUSGABE)")
    print("=" * 80)

    header = (
        f"{'Tag':<12} {'Filiale':<8} {'Kasse':<6} {'Artikel':<8} "
        f"{'Bezeichnung':<34} {'Von':<8} {'Bis':<8} "
        f"{'Menge':>10}"
    )
    print(header)
    print("-" * 80)

    for row in params:
        tag, filiale, kasse, artikel, bez, von, bis, menge, datum, zeit = row

        print(
            f"{tag.strftime('%Y-%m-%d'):<12} "
            f"{filiale:<8} "
            f"{kasse:<6} "
            f"{artikel:<8} "
            f"{bez:<34} "
            f"{von:<8} "
            f"{bis:<8} "
            f"{menge:>10.2f} "
            f"{datum:<10} "
            f"{zeit:<6}"
        )

    print("=" * 80)

# ============================================================================
# HAUPTPROGRAMM
# ============================================================================

def artikelfrequenzbericht(report_date: str):
    # print(f"ARTIKELFREQUENZBERICHT {report_date}  Version: {VERSION}")
    common.LogBuch(f"Start Bericht für Datum {report_date} Version {VERSION}","",)
    
    # Erstelle Filter für genau dieses Datum und alle Filialen
    # chainstore_id wird hier bewusst leer gelassen, damit kein
    # chainstoreid-Filter gesetzt wird.
    date_filter = build_date_filter(report_date, report_date, "")
    
    # Rufe POSJournalHeader ab
    headers = fetch_api_data("posjournalheader", date_filter)
    
    if not headers:
        common.LogBuch("\n❌ Keine Header-Daten gefunden. Bitte Konfiguration prüfen.")
        return False
    
    # Extrahiere alle salerowids
    salerowids = [h["salerowid"] for h in headers]
    print(f"\n📋 {len(salerowids)} Verkäufe gefunden")
    
    lines = fetch_lines_by_salerowids(salerowids)
    
    if not lines:
        common.LogBuch("\n❌ Keine Verkaufszeilen gefunden.")
        return False
    
    # Aggregiere die Daten
    frequency_report = aggregate_sales_data(headers, lines)
    
    if not frequency_report:
        common.LogBuch("\n❌ Keine Daten zum Aggregieren gefunden.")
        return False
    
    # Speichere die Daten in der Datenbank
    report_data = build_report_data(frequency_report)
    
    try:
        save_to_database(report_data)

    except Exception as e:
        print(f"⚠️  Fehler beim Speichern in der Datenbank: {e}")
        common.LogBuch(f"Artikelfrequenz: Fehler beim Speichern in der Datenbank: {e}", "kritisch")
        return False
    return True

if __name__ == "__main__":
    report_date = "2026-01-07"
    artikelfrequenzbericht(report_date)
    print("fertig")

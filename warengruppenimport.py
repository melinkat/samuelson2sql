"""
Warengruppenimport Neu
==========================================
Importiert Verkaufsdaten nach Warengruppen in die SQL-Datenbank.
Verwendet die Mappings aus der samuelson2sql.ini für die Zuordnung.

Erstellt: 2025-11-28
2026-01-15  API-Daten ItemPro "validfrom bis validuntil" beachtet
2026-01-16  Version 1.0
20226-02-25 V 1.2  Debug Ausgaben entfernt
"""
import os
import sys
import pandas as pd
import requests
from requests.auth import HTTPBasicAuth 
from datetime import datetime, timedelta
import configparser
import common 

VERSION = "1.1"
DEBUG = False


# Add the parent directory to Python path
script_dir = os.path.dirname(os.path.abspath(__file__))
if script_dir not in sys.path:
    sys.path.insert(0, script_dir)


# API-Konfiguration aus INI-Datei
BASE_URL = common.GetProfile("BASE_URL", "https://8e8304bb980c44fc81d127375b2b4955.samuelson.de:8033/BackPro_BC_25/api/samuelson/posdata/v1.0/companies(8c584516-3f2a-499f-946f-85b5497c7f64)")
COMPANY_ID = common.GetProfile("COMPANY_ID", "8c584516-3f2a-499f-946f-85b5497c7f64")
USERNAME = common.GetProfile("USERNAME", "CHRISTOPHHATSCHER")
PASSWORD = common.GetProfile("PASSWORD", "KtFGz1RnVOehUymF8pI065jC7QgzRsJN3m4AHRq+yFw=")

def fetch_api_data(endpoint):
    """Fetch data from the API endpoint."""
    url = f"{BASE_URL}/{endpoint}"
#    print(f"Fetching data from: {endpoint}")     # DEBUG Ausgabe
    try:
        response = requests.get(
            url, 
            auth=HTTPBasicAuth(USERNAME, PASSWORD), 
            verify=True,
            timeout=30
        )
        response.raise_for_status()
        data = response.json()
        return data.get('value', [])
    except requests.exceptions.RequestException as e:
        print(f"Error fetching data from {endpoint}: {e}")
        if hasattr(e, 'response') and e.response is not None:
            print(f"Status Code: {e.response.status_code}")
            print(f"Response: {e.response.text[:500]}")
        return None


def load_warengruppen_mapping(ini_path):
    """Load product group mappings from INI file."""
    wg_mapping = {}
    wg_descriptions = {}
    
    try:
        config = configparser.ConfigParser()
        config.read(ini_path, encoding='utf-8-sig')
        
        if 'ARTIKEL_ZU_WARENGRUPPE_ALT' in config:
            for key, value in config['ARTIKEL_ZU_WARENGRUPPE_ALT'].items():
                if '|' in value:
                    wg_nummer, wg_beschreibung = value.split('|', 1)
                    wg_mapping[key] = wg_nummer.strip()
                    wg_descriptions[key] = wg_beschreibung.strip()
                else:
                    wg_mapping[key] = value.strip()
                    wg_descriptions[key] = ""
                    
        return wg_mapping, wg_descriptions
        
    except Exception as e:
        common.LogBuch(f"Fehler beim Lesen der Warengruppen-Mapping: {str(e)}", "warnung")
        return {}, {}

def map_warengruppe(raw_wg, wg_mapping, wg_descriptions):
    """Mappt AG_/PG_-Codes oder AK-Codes auf 2-stellige Warengruppe + Bezeichnung."""
    raw_wg = str(raw_wg) if raw_wg is not None else ""
    
    # Ziffernteil extrahieren
    if raw_wg.startswith(('AG_', 'PG_')):
        key = raw_wg[3:]              # z.B. "AG_101" -> "101"
    else:
        key = "".join(ch for ch in raw_wg if ch.isdigit())  # z.B. "1" oder "101"
    #print("Key: ", key)
    wg_code = "00"
    wg_bez = raw_wg  # Fallback
    # Für Debug-Ausgabe immer initialisieren
    ak_code2 = key.zfill(2) if key else ""
    
    # 1) Direkter Treffer: AG_/PG_-Fall, Key ist INI-Schlüssel (101, 201, 303, ...)
    if key in wg_mapping:
        mapped_code = wg_mapping[key]          # z.B. "01"
        wg_bez = wg_descriptions.get(key, raw_wg)
        # Code genau 2-stellig lassen/erzwingen
        wg_code = str(mapped_code).strip()[:2].zfill(2)
    
    else:
        # 2) Indirekter Treffer: AK-Code (1,5,9,...) -> Code aus INI-Werten
        # ak_code2 wurde oben bereits initialisiert
        beschr = None
        
        # Suche einen INI-Eintrag, dessen 2-stelliger Code == ak_code2 ist
        for ini_key, num in wg_mapping.items():
            num2 = str(num).strip()[:2].zfill(2)
            if num2 == ak_code2:
                beschr = wg_descriptions.get(ini_key)
                if beschr:
                    break
        
        if beschr:
            wg_code = ak_code2
            wg_bez = beschr
        else:
            # 3) Fallback: einfach etwas Stabiler aus raw_wg ableiten
            alnum = "".join(ch for ch in raw_wg if ch.isalnum())
            wg_code = (alnum[:2] or '00').ljust(2, '0')
            wg_bez = raw_wg
    
    # SQL-Feldbreite beachten
    wg_bez = str(wg_bez)[:32].ljust(32)  # nchar(38) in SQL ist mehr als genug
    # print(ak_code2, wg_code, wg_bez)
    
    return wg_code, wg_bez


def save_to_database(df, report_date_str):
    """
    Speichert die Daten in der Datenbanktabelle TabKakomWarengruppen.
    Filtert nach dem übergebenen Datum.
    
    :param df: DataFrame mit den zu speichernden Daten
    :param report_date_str: Berichtsdatum im Format 'YYYY-MM-%d'
    """
    try:
        # Datenbankverbindung herstellen über common
        cursor = common.dboeffnen()
        conn = common.conn  # wird in dboeffnen global gesetzt
        
        # Datum und Zeit formatieren
        report_date = datetime.strptime(report_date_str, '%Y-%m-%d')
        datum_formatted = report_date.strftime('%d%m%Y')  # ttmmjjjj
        zeit_formatted = datetime.now().strftime('%H%M')   # hhmm
        
        # SQL für den Insert vorbereiten
        insert_sql = """
        INSERT INTO TabKakomWarengruppen 
        (Tag, Filiale, Kasse, Warengruppe, WarengruppeBez, Verkaufsmenge, Umsatz, Datum, Zeit)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """
        
        # Daten einfügen
        for idx, row in df.iterrows():
            # Ggf. "GESAMT"-Zeilen überspringen, falls vorhanden
            if str(row.get('Warengruppe', '')).upper() == 'GESAMT':
                continue

            # Nur Zeilen für das gewünschte Datum übernehmen
            if pd.to_datetime(row['Verkaufsdatum']).strftime('%Y-%m-%d') != report_date_str:
                continue

            try:
                tag_dt = pd.to_datetime(row['Verkaufsdatum'])
                filiale = str(row.get('Filiale', '')).zfill(4)[:4]
                kasse = str(row.get('Kasse', '')).zfill(2)[:2]

                # Warengruppe-Code und -Bezeichnung direkt aus df_result verwenden
                # WG_Code: z.B. "01"
                raw_wg_code = str(row.get('WG_Code', '')).strip()
                wg_code2 = raw_wg_code[-2:].zfill(2) if raw_wg_code else '00'

                # WarengruppeBez: z.B. "Brot erm"
                wg_bez = str(row.get('WarengruppeBez', '')).strip()[:32].ljust(32)

                menge = float(row['Menge Gesamt'])
                umsatz = float(row['Umsatz Gesamt (EUR)'])

                # WG = Code + Bez, Feld ist nchar(19)
                wg = (wg_code2 + wg_bez)[:19].ljust(19)

                # Vorhandenen Datensatz mit gleichem Schlüssel löschen
                delete_sql = (
                    "DELETE FROM TabKakomWarengruppen "
                    "WHERE Tag = ? AND Filiale = ? AND Kasse = ? AND Warengruppe = ?"
                )
                cursor.execute(
                    delete_sql,
                    (
                        tag_dt,
                        filiale,
                        kasse,
                        wg_code2,
                    ),
                )

                cursor.execute(insert_sql, (
                    tag_dt,
                    filiale,
                    kasse,
                    wg_code2,
                    wg_bez,
                    menge,
                    umsatz,
                    datum_formatted,
                    zeit_formatted
                ))
            except Exception as ie:
                common.LogBuch(f"DB-Insert-Fehler bei Zeile {idx}: {str(ie)}", "kritisch")
                common.LogBuch(
                    f"Werte: Tag={tag_dt} | Filiale='{filiale}' | Kasse='{kasse}' | "
                    f"Warengruppe(raw)='{row.get('Warengruppe')}' -> '{wg_code2}' | "
                    f"WarengruppeBez='{wg_bez.strip()}' | Menge={menge} | Umsatz={umsatz} | "
                    f"Datum='{datum_formatted}' | Zeit='{zeit_formatted}'"
                )
                try:
                    common.LogBuch(
                        f"Längen: Filiale={len(filiale)} | Kasse={len(kasse)} | "
                        f"Warengruppe={len(wg_code2)} | WarengruppeBez={len(wg_bez)}"
                    )
                except Exception:
                    pass
                raise

        conn.commit()
        common.LogBuch(f"Erfolgreich {len(df)} Datensätze in die Datenbank importiert.")
        return True
        
    except Exception as e:
        try:
            conn.rollback()
        except Exception:
            pass
        common.LogBuch(f"Fehler beim Speichern in die Datenbank: {str(e)}", "kritisch")
        return False
    finally:
        try:
            cursor.close()
            conn.close()
        except Exception:
            pass
        
def warengruppenimport(report_date_str):
    try:
        common.LogBuch(f"Starte Warengruppen-Import für {report_date_str} Verion {VERSION}")
            
        # Lade Produktgruppen-Mapping aus .ini
        ini_path = common.INI_PATH                  # ini-file aus common.py holen
        wg_mapping, wg_descriptions = load_warengruppen_mapping(ini_path)
        
        # API endpoints für Verkaufsdaten
        header_endpoint = f"POSJournalHeader?$filter=enterbusinessday eq {report_date_str}"
        line_endpoint = "POSJournalLine"
        
        # Verkaufsdaten laden
        # common.LogBuch("Lade Verkaufsdaten...")
        header_data = fetch_api_data(header_endpoint)
        line_data = fetch_api_data(line_endpoint)

        if not header_data or not line_data:
            common.LogBuch("Fehler beim Abrufen der Verkaufsdaten", "kritisch")
            return False
            
        # Convert to DataFrames
        df_header = pd.DataFrame(header_data)
        df_line = pd.DataFrame(line_data)
        
        # === Hierarchie-Daten laden: Item -> AK und PG ===
        itemprop_ak_endpoint = "ItemProp?$filter=propertyid eq 'ProductGroupCodes' and propertyindex eq 'AK'"
        itemprop_pg_endpoint = "ItemProp?$filter=propertyid eq 'ProductGroupCodes' and propertyindex eq 'PG'"

        itemprop_ak_data = fetch_api_data(itemprop_ak_endpoint)
        itemprop_pg_data = fetch_api_data(itemprop_pg_endpoint)
        df_itemprop_ak = pd.DataFrame(itemprop_ak_data or [])
        df_itemprop_pg = pd.DataFrame(itemprop_pg_data or [])

        # Nur die zum Berichtstag gueltigen ItemProp-Eintraege verwenden
        # (validfrom <= report_date <= validuntil bzw. offenes Ende)
        # Hinweis: validfrom/validuntil werden als UTC-Timestamps geparst,
        # daher den Stichtag ebenfalls nach UTC lokalisieren.
        stichtag = pd.to_datetime(report_date_str).tz_localize('UTC')

        def _filter_by_validity(df):
            """Filtert ItemProp-Eintraege nach validfrom/validuntil.

            Achtung: Die API verwendet 0001-01-01T... als "seit immer gueltig".
            Diese Werte liegen ausserhalb des Pandas-Timestamp-Bereichs und
            muessen vor der Konvertierung auf ein frueheres gueltiges Datum
            (z.B. 1900-01-01) gemappt werden.
            """
            if df.empty:
                return df
            if 'validfrom' not in df.columns or 'validuntil' not in df.columns:
                return df

            df = df.copy()

            # Als String betrachten und Jahr 0001 auf ein fruehes gueltiges
            # Datum schieben, damit pd.to_datetime nicht mit "out of bounds"
            # abstuerzt. Semantik: 0001 = "seit immer".
            vf_raw = df['validfrom'].astype(str)
            vu_raw = df['validuntil'].astype(str)

            vf_norm = vf_raw.where(~vf_raw.str.startswith('0001-'),
                                   '1900-01-01T00:00:00Z')

            df['validfrom'] = pd.to_datetime(vf_norm, errors='coerce', utc=True)
            df['validuntil'] = pd.to_datetime(vu_raw, errors='coerce', utc=True)

            mask = (df['validfrom'] <= stichtag) & (
                df['validuntil'].isna() | (stichtag <= df['validuntil'])
            )
            return df[mask]

        df_itemprop_ak = _filter_by_validity(df_itemprop_ak)
        df_itemprop_pg = _filter_by_validity(df_itemprop_pg)

        # === Hierarchie Item -> PG / AK -> WarengruppeRaw (z.B. AG_201 / 5) ===
        # Item -> PG (Produktgruppe, z.B. "AG_201")
        if not df_itemprop_pg.empty and 'itemid' in df_itemprop_pg.columns and 'value' in df_itemprop_pg.columns:
            df_item_pg = (
                df_itemprop_pg[['itemid', 'value']]
                .rename(columns={'value': 'PG_Code'})
            )
        else:
            df_item_pg = pd.DataFrame(columns=['itemid', 'PG_Code'])

        # Item -> AK (Artikelkategorie, z.B. "5")
        if not df_itemprop_ak.empty and 'itemid' in df_itemprop_ak.columns and 'value' in df_itemprop_ak.columns:
            df_item_ak = (
                df_itemprop_ak[['itemid', 'value']]
                .rename(columns={'value': 'AK_Code'})
            )
        else:
            df_item_ak = pd.DataFrame(columns=['itemid', 'AK_Code'])

        # Beide Ebenen zusammenführen, PG hat Vorrang vor AK
        if not df_item_pg.empty or not df_item_ak.empty:
            df_item_hier = pd.merge(df_item_pg, df_item_ak, on='itemid', how='outer')
            df_item_hier['WarengruppeRaw'] = df_item_hier['PG_Code'].fillna(df_item_hier['AK_Code'])
        else:
            df_item_hier = pd.DataFrame(columns=['itemid', 'WarengruppeRaw'])

        # Hierarchie auf df_line mappen
        if 'itemid' in df_line.columns and not df_item_hier.empty:
            df_line = df_line.merge(
                df_item_hier[['itemid', 'WarengruppeRaw']],
                on='itemid',
                how='left'
            )
        else:
            df_line['WarengruppeRaw'] = None

        # Merge Header und Line Daten
        df_sales = pd.merge(
            df_line,
            df_header[['salerowid', 'enterbusinessday', 'chainstoreid', 'cashboxid']],
            on='salerowid',
            how='inner'
        )
        
        # Filter for SALE transactions
        if 'saletype' in df_sales.columns:
            df_sales = df_sales[df_sales['saletype'].astype(str).str.upper() == 'SALE']
            
            
        if 'saletype' in df_sales.columns:
            print("unique saletype:", df_sales['saletype'].dropna().astype(str).str.upper().unique())
        
        print("Anteil der gruppeRaw != NaN:",
              df_sales['WarengruppeRaw'].notna().mean() if 'WarengruppeRaw' in df_sales.columns else "Spalte fehlt")            
        # Group by Warengruppe (aus Hierarchie: WarengruppeRaw)
    
        # FALLBACK: Wenn keine WarengruppeRaw vorhanden, ersatzweise itemid verwenden
        if 'WarengruppeRaw' not in df_sales.columns or df_sales['WarengruppeRaw'].notna().sum() == 0:
            common.LogBuch("Warnung: Keine Hierarchiedaten (ItemProp PG/AK) gefunden – "
                        "verwende itemid als WarengruppeRaw (Fallback).", "warnung")
            df_sales['WarengruppeRaw'] = df_sales['itemid'].astype(str)            
        
        # Group by Warengruppe (aus Hierarchie: WarengruppeRaw)
        df_grouped = df_sales.groupby(
            ['enterbusinessday', 'chainstoreid', 'cashboxid', 'WarengruppeRaw']
        ).agg({
            'quantity': 'sum',
            'totalamount': 'sum'
        }).reset_index()
             
        # Prepare final DataFrame
        result = []
        for _, row in df_grouped.iterrows():
            wg_raw = row['WarengruppeRaw'] if pd.notna(row['WarengruppeRaw']) else ''
            
            # Map WarengruppeRaw (z.B. AG_101) über INI auf alte Warengruppe
            wg_code, wg_bez = map_warengruppe(
                wg_raw,
                wg_mapping,
                wg_descriptions
            )

            # Gezielt Debug-Ausgabe: Datum, Filiale, Kasse, PG/AK (WarengruppeRaw),
            # ermittelter WG_Code, Bezeichnung, Menge und Umsatz
            if DEBUG:
                print(
                    "DBG-WG:",
                    "Datum=", row['enterbusinessday'],
                    "Filiale=", row['chainstoreid'],
                    "Kasse=", row['cashboxid'],
                    "PG/AK=", wg_raw,
                    "WG_Code=", wg_code,
                    "WG_Bez=", wg_bez.strip(),
                    "Menge=", row['quantity'],
                    "Umsatz=", row['totalamount'],
                )
            
            result.append({
                'Verkaufsdatum':         row['enterbusinessday'],
                'Filiale':               row['chainstoreid'],
                'Kasse':                 row['cashboxid'],
                'Warengruppe':           wg_raw,           # z.B. AG_101
                'WarengruppeBez':        wg_bez.strip(),   # z.B. "Brot erm"
                'Menge Gesamt':          row['quantity'],
                'Umsatz Gesamt (EUR)':   row['totalamount'],
                'WG_Code':               wg_code,          # z.B. "01"
                'WG_Bez':                wg_bez
            })
        
        df_result = pd.DataFrame(result)
        
        # Vor Aggregation: eine Zeile je AG_xxx/PG_xxx. Mehrere AGs können aber
        # auf die gleiche alte Warengruppe (WG_Code) fallen. Für die Datenbank
        # und den Vergleich sollen diese je Tag/Filiale/Kasse/WG_Code
        # zusammengefasst werden.
        if not df_result.empty:
            df_agg = (
                df_result
                .groupby(
                    ['Verkaufsdatum', 'Filiale', 'Kasse', 'WG_Code', 'WarengruppeBez'],
                    as_index=False
                )
                .agg({
                    'Menge Gesamt': 'sum',
                    'Umsatz Gesamt (EUR)': 'sum',
                })
            )
        else:
            df_agg = df_result

        # Save to database (aggregierte Werte je WG_Code)
        if not df_agg.empty:
            success = save_to_database(df_agg, report_date_str)
            
            if success:
                common.LogBuch("Import erfolgreich abgeschlossen")
                return True
            else:
                common.LogBuch("Fehler beim Speichern in die Datenbank", "kritisch")
                return False
        else:
            common.LogBuch("Keine Daten zum Importieren gefunden", "warnung")
            return False
            
    except Exception as e:
        common.LogBuch(f"Kritischer Fehler: {str(e)}", "kritisch")
        return False
    
    
if __name__ == '__main__':
    # Get report date (default to yesterday)
    report_date = (datetime.now() - timedelta(days=1)).strftime('%Y-%m-%d')
    #report_date = "2026-01-07"
    
    # Check for command line argument
    if len(sys.argv) > 1:
        try:
            # Validate date format
            datetime.strptime(sys.argv[1], '%Y-%m-%d')
            report_date = sys.argv[1]
        except ValueError:
            print("Ungültiges Datumsformat. Verwenden Sie YYYY-MM-DD")
            sys.exit(1)
    
    # Run import
    success = warengruppenimport(report_date)
    sys.exit(0 if success else 1)
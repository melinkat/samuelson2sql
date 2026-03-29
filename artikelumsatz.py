"""
artikelumsatz_v4_combi_split.py

Version 4.3
- ItemProp wird einmal geladen
- ProductGroupCodes (propertyindex='PG', chainstoreid='') wird global ausgewertet
- Artikelnummer bleibt intern im API-Format
- DB bekommt 5-stellige Artikelnummer erst beim Speichern
- Verkauf, Retouren, Bestellmenge und ComparePrice werden gemeinsam aggregiert
- SQL-Fallback für Artikelbezeichnung, MwSt und Preis
- COMBI-Splitting:
    * SALE   -> buchen
    * COMBI  -> buchen
    * CSALE  -> NICHT buchen (nur Container/Parent)
    * Dubletten identischer JournalLines werden übersprungen
"""

import base64
from datetime import datetime, date, timedelta
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation
import sys

import requests
import urllib3

import common

VERSION = "4.3-DB-Fallback entfernt"

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)


def api_artikelnummer(value):
    return str(value or "").strip()


def db_artikelnummer(value):
    s = str(value or "").strip()
    if s.isdigit():
        return s.zfill(5)
    return s


def norm_filiale(value):
    s = str(value or "").strip()
    if s.isdigit():
        return s.zfill(4)
    return s


def norm_kasse(value):
    s = str(value or "").strip()
    if s.isdigit():
        return s.zfill(2)
    return s


def to_decimal(value, default="0"):
    try:
        s = str(value or default).replace(",", ".").strip()
        if not s:
            s = default
        return Decimal(s)
    except (InvalidOperation, TypeError, ValueError):
        return Decimal(default)


def round2(value):
    return float(to_decimal(value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def load_warengruppe_mapping():
    mapping = {}
    try:
        section = common.GetProfileSection("ARTIKEL_ZU_WARENGRUPPE_ALT") or {}
        for ag_code, ini_value in section.items():
            ag_code = str(ag_code or "").strip()
            ini_value = str(ini_value or "").strip()
            if not ag_code:
                continue
            wg_short = ini_value.split("|", 1)[0].strip()
            if wg_short.isdigit():
                mapping[ag_code] = wg_short.zfill(3)
        common.LogBuch(f"Warengruppen-Mapping geladen: {len(mapping)}", "debug")
    except Exception as e:
        common.LogBuch(f"Warengruppen-Mapping konnte nicht geladen werden: {e}", "warnung")
    return mapping


class SamuelsonAPI:
    PAGE_SIZE = 1000

    def __init__(self):
        self.base_url = common.GetProfile("BASE_URL", "")
        username = common.GetProfile("USERNAME", "")
        raw_password = common.GetProfile("PASSWORD", "")

        try:
            password = base64.b64decode(raw_password).decode("utf-8")
        except Exception:
            password = raw_password

        self.session = requests.Session()
        self.session.auth = (username, password)
        self.session.verify = False
        self.session.headers.update({"Accept": "application/json"})

    def _get(self, endpoint, params=None):
        url = f"{self.base_url}/{endpoint}"
        try:
            response = self.session.get(url, params=params, timeout=120)
            response.raise_for_status()
            data = response.json()
            return data.get("value", data) if isinstance(data, dict) else data
        except requests.exceptions.RequestException as e:
            common.LogBuch(f"API-Fehler bei {endpoint}: {e}", "kritisch")
            return []

    def get_all(self, endpoint, extra_params=None):
        all_records = []
        skip = 0
        params = dict(extra_params or {})
        params["$top"] = self.PAGE_SIZE
        while True:
            params["$skip"] = skip
            page = self._get(endpoint, params)
            if not page:
                break
            all_records.extend(page)
            if len(page) < self.PAGE_SIZE:
                break
            skip += self.PAGE_SIZE
        return all_records

    def get_journal_headers(self, businessday):
        return self.get_all("POSJournalHeader", {"$filter": f"enterbusinessday eq {businessday}"})

    def get_journal_lines_for_headers(self, journal_headers, batch_size=40):
        sale_ids = [h.get("salerowid") for h in journal_headers if h.get("salerowid")]
        all_lines = []
        for i in range(0, len(sale_ids), batch_size):
            chunk = sale_ids[i:i + batch_size]
            if not chunk:
                continue
            or_filter = " or ".join([f"salerowid eq {sid}" for sid in chunk])
            all_lines.extend(self.get_all("POSJournalLine", {"$filter": or_filter}))
        return all_lines

    def get_item_daily_value_props(self, businessday):
        return self.get_all("ItemDailyValueProp", {"$filter": f"businessday eq {businessday}"})

    def get_item_props(self):
        return self.get_all("ItemProp")


class UmsatzImporter:
    def __init__(self, api=None):
        self.api = api if api is not None else SamuelsonAPI()
        self.cursor = common.dboeffnen()
        self.conn = common.conn

    def load_sql_fallback_map(self):
        sql = """
            WITH ranked AS (
                SELECT
                    RIGHT(REPLICATE('0', 5) + LTRIM(RTRIM(COALESCE(CAST(Artikelnummer AS varchar(50)), ''))), 5) AS ArtikelnummerNorm,
                    LTRIM(RTRIM(COALESCE(Artikelbezeichnung, ''))) AS Artikelbezeichnung,
                    MwSt1, MwSt2, MwSt3, MwSt, Preis, Tag, Datum, Zeit,
                    ROW_NUMBER() OVER (
                        PARTITION BY RIGHT(REPLICATE('0', 5) + LTRIM(RTRIM(COALESCE(CAST(Artikelnummer AS varchar(50)), ''))), 5)
                        ORDER BY CONVERT(date, Tag) DESC, COALESCE(Datum, '') DESC, COALESCE(Zeit, '') DESC
                    ) AS rn
                FROM TabKakomArtikelUmsatz
                WHERE NULLIF(LTRIM(RTRIM(COALESCE(CAST(Artikelnummer AS varchar(50)), ''))), '') IS NOT NULL
            )
            SELECT ArtikelnummerNorm, Artikelbezeichnung, MwSt1, MwSt2, MwSt3, MwSt, Preis
            FROM ranked
            WHERE rn = 1
        """
        fallback = {}
        try:
            self.cursor.execute(sql)
            rows = self.cursor.fetchall()
            for row in rows:
                art_db = str(row[0] or "").strip()
                art_api = art_db.lstrip("0") or "0"
                fallback[art_api] = {
                    "artikelbezeichnung": str(row[1] or "").strip(),
                    "mwst1": str(row[2] or "0"),
                    "mwst2": str(row[3] or "0"),
                    "mwst3": str(row[4] or "0"),
                    "mwst": float(row[5]) if row[5] is not None else None,
                    "preis": float(row[6]) if row[6] is not None else 0.0,
                }
        except Exception as e:
            common.LogBuch(f"SQL-Fallback konnte nicht geladen werden: {e}", "warnung")
        return fallback

    def get_vat_fields(self, vat_category):
        mwst1, mwst2, mwst3 = "0", "0", "0"
        mwst = None
        if vat_category == "A":
            mwst1 = "1"; mwst = 0
        elif vat_category == "B":
            mwst2 = "1"; mwst = 19
        elif vat_category == "C":
            mwst3 = "1"; mwst = 7
        return mwst1, mwst2, mwst3, mwst

    # In deiner Klasse UmsatzImporter:
    def delete_day_store_cashbox(self, tag_value, filiale, kasse):
        # Sicherstellen, dass wir nur das Datum ohne Uhrzeit haben
        if isinstance(tag_value, (datetime, date)):
            tag_str = tag_value.strftime("%Y-%m-%d")
        else:
            tag_str = str(tag_value)[:10]

        filiale_key = norm_filiale(filiale)
        kasse_key = norm_kasse(kasse)

        # Lösche nur diesen einen Tag, diese Filiale und diese Kasse
        delete_sql = """
            DELETE FROM TabKakomArtikelUmsatz
            WHERE CAST([Tag] AS DATE) = ?
              AND [Filiale] = ?
              AND [Kasse] = ?
        """
        # Hier nutzen wir einfache Parameter ohne komplexe SQL-Formatierung im WHERE,
        # da die Werte in Python bereits genormt wurden (z.B. zfill)
        self.cursor.execute(delete_sql, (tag_str, filiale_key, kasse_key))

        common.LogBuch(
                f"Vorhandene Artikelumsatz-Daten gelöscht: Tag={tag_str} Filiale={filiale_key} Kasse={kasse_key}",
                "debug"
            )

    def upsert(self, d):
        try:
            # 1. Daten für die Datenbank vorbereiten
            artikel_key_db = db_artikelnummer(d.get("artikelnummer"))  #

            # Hilfsfunktion für numerische Werte (konvertiert 0 zu None für die DB)
            def to_float_or_none(value):
                try:
                    val = float(value or 0)
                    return val if val != 0.0 else None
                except (ValueError, TypeError):
                    return None

            # 2. Reiner INSERT-Befehl (Löschen passierte bereits vorab in 'process')
            insert_sql = """
                INSERT INTO TabKakomArtikelUmsatz (
                    Tag, Filiale, Kasse, Artikelnummer, Artikelbezeichnung,
                    Preiseingabe, Warengruppe, Preis, MwSt1, MwSt2, MwSt3, MwSt,
                    VerkMenge, Umsatz, BestellMenge, Retour, InventurMenge,
                    Gutschrift, PersonalKauf, GutschriftErloese, Datum, Zeit
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """  #

            params = (
                d["tag"], d["filiale"], d["kasse"], artikel_key_db,
                d["artikelbezeichnung"], d["preiseingabe"], d["warengruppe"],
                to_float_or_none(d.get("preis")),
                d["mwst1"], d["mwst2"], d["mwst3"], to_float_or_none(d.get("mwst")),
                to_float_or_none(d.get("verkmenge")), to_float_or_none(d.get("umsatz")),
                to_float_or_none(d.get("bestellmenge")), to_float_or_none(d.get("retour")),
                to_float_or_none(d.get("inventurmenge")), to_float_or_none(d.get("gutschrift")),
                to_float_or_none(d.get("personalkauf")), to_float_or_none(d.get("gutschriftErloese")),
                d["datum"], d["zeit"]
            )  #

            self.cursor.execute(insert_sql, params)  #
            return "I"

        except Exception as e:
            # Bei Fehlern innerhalb einer Transaktion ist ein Rollback wichtig
            self.conn.rollback()  #
            common.LogBuch(f"Fehler beim Speichern Artikel {str(d.get('artikelnummer')).strip()}: {e}", "kritisch")  #
            return "E"

    def process(self, businessday, store_ids=None):
        now = datetime.now()
        abruf_datum = now.strftime("%Y%m%d")
        abruf_zeit = now.strftime("%H%M")

        if isinstance(businessday, str):
            tag_dt = datetime.strptime(businessday[:10], "%Y-%m-%d")
            businessday_key = businessday[:10]
        elif isinstance(businessday, datetime):
            tag_dt = datetime.combine(businessday.date(), datetime.min.time())
            businessday_key = businessday.strftime("%Y-%m-%d")
        elif isinstance(businessday, date):
            tag_dt = datetime.combine(businessday, datetime.min.time())
            businessday_key = businessday.strftime("%Y-%m-%d")
        else:
            raise ValueError("businessday muss str, datetime oder date sein")

        store_ids_norm = None
        if store_ids:
            store_ids_norm = {norm_filiale(s) for s in store_ids if str(s).strip()}

        journal_headers_all = self.api.get_journal_headers(businessday_key)
        if store_ids_norm:
            journal_headers = [h for h in journal_headers_all if norm_filiale(h.get("storeid") or h.get("chainstoreid") or h.get("store")) in store_ids_norm]
        else:
            journal_headers = journal_headers_all

        if not journal_headers:
            common.LogBuch(f"Keine Verkaufsdaten für {businessday_key} gefunden.", "warnung")
            return

        header_by_sale = {h.get("salerowid"): h for h in journal_headers if h.get("salerowid") is not None}
        journal_lines = self.api.get_journal_lines_for_headers(journal_headers) or []
        item_daily_props = self.api.get_item_daily_value_props(businessday_key) or []
        item_props = self.api.get_item_props() or []

        rerun_targets = set()

        for line in journal_lines:
            sale_id = line.get("salerowid")
            header = header_by_sale.get(sale_id, {})

            filiale = norm_filiale(
                header.get("chainstoreid")
                or header.get("storeid")
                or line.get("storeid")
                or line.get("store")
            )
            kasse = norm_kasse(header.get("cashboxid") or line.get("cashboxid") or "01")

            if filiale and kasse:
                rerun_targets.add((filiale, kasse))

        for filiale, kasse in sorted(rerun_targets):
            self.delete_day_store_cashbox(tag_dt, filiale, kasse)        
        agg = {}
        sql_fallback_map = {}     # self.load_sql_fallback_map()
        warengruppe_ini_map = load_warengruppe_mapping()
        warengruppe_global = {}

        def ensure_rec(tag, filiale, kasse, artikelnummer):
            key = (tag, filiale, kasse, artikelnummer)
            if key not in agg:
                agg[key] = {
                    "tag": tag, "filiale": filiale, "kasse": kasse, "artikelnummer": artikelnummer,
                    "artikelbezeichnung": "", "preiseingabe": "0", "warengruppe": "000", "preis": 0.0,
                    "mwst1": "0", "mwst2": "0", "mwst3": "0", "mwst": None,
                    "verkmenge": 0.0, "umsatz": 0.0, "bestellmenge": 0.0, "retour": 0.0,
                    "inventurmenge": 0.0, "gutschrift": 0.0, "personalkauf": 0.0, "gutschriftErloese": 0.0,
                    "datum": abruf_datum, "zeit": abruf_zeit,
                }
            return agg[key]

        for prop in item_props:
            propertyid = str(prop.get("propertyid") or "").strip()
            propertyindex = str(prop.get("propertyindex") or "").strip()
            chainstoreid = str(prop.get("chainstoreid") or "").strip()
            artikelnummer = api_artikelnummer(prop.get("itemnumber") or prop.get("itemid"))
            value = str(prop.get("value") or "").strip()
            if propertyid == "ProductGroupCodes" and propertyindex == "PG" and chainstoreid == "" and artikelnummer:
                if value.startswith(("AG_", "PG_")):
                    ag_code = "".join(c for c in value[3:].strip() if c.isdigit())
                    wg = warengruppe_ini_map.get(ag_code)
                    if wg:
                        warengruppe_global[artikelnummer] = wg

        article_cashbox_map = {}
        artikelname_map = {}
        artikelname_global = {}
        vat_map = {}
        vat_global = {}
        preis_map = {}
        preis_global = {}
        seen_lines = set()

        for line in journal_lines:
            sale_id = line.get("salerowid")
            linetype = str(line.get("linetype") or "").strip().upper()

            dedupe_key = (
                line.get("salerowid"), line.get("position"), line.get("parentposition"),
                line.get("itemid"), str(line.get("quantity")), str(line.get("totalamount")), linetype
            )
            if dedupe_key in seen_lines:
                print("COMBIDEBUG_DUPLICATE_SKIP", dedupe_key)
                continue
            seen_lines.add(dedupe_key)

            if linetype == "CSALE":
                print("COMBIDEBUG_SKIP_PARENT", "SaleID:", sale_id, "Position:", line.get("position"),
                      "Artikel:", line.get("itemid"), "Name:", line.get("itemname"), "Betrag:", line.get("totalamount"))
                continue

            if linetype not in ("SALE", "COMBI"):
                continue

            header = header_by_sale.get(sale_id, {})
            filiale = norm_filiale(header.get("chainstoreid") or header.get("storeid") or line.get("storeid") or line.get("store"))
            kasse = norm_kasse(header.get("cashboxid") or line.get("cashboxid") or "01")
            artikelnummer = api_artikelnummer(line.get("itemnumber") or line.get("itemid"))
            
            if not filiale or not kasse or not artikelnummer:
                continue
            if bool(line.get("iscanceled")) or bool(line.get("isvoid")):
                continue
            
            vat_category = str(line.get("vatcategory") or "").strip()
            mwst1, mwst2, mwst3, mwst = self.get_vat_fields(vat_category)
            qty = round2(line.get("quantity") or 0)
            umsatz = round2(line.get("totalamount") or 0)
            artikelbezeichnung = str(line.get("itemname") or line.get("description") or "").strip()[:32]
            preis = round2(line.get("unitprice") or 0)
            if preis == 0.0 and qty:
                preis = round2(Decimal(str(umsatz)) / Decimal(str(qty)))

            orig_price_rowid = int(line.get("origpricerowid") or 0)
            found_price_rowid = int(line.get("foundpricerowid") or 0)

            # Technische 0,00-SALE-Zeilen (z.B. Pack-/Multiplikator-/Hilfsartikel)
            # nicht als echten Artikelumsatz buchen.
            if (
                linetype == "SALE"
                and qty > 0
                and umsatz == 0.0
                and preis == 0.0
                and orig_price_rowid == 0
                and found_price_rowid == 0
            ):
                print("SKIP_ZERO_SALE_ARTICLE", "SaleID:", sale_id, "Position:", line.get("position"),
                      "Artikel:", artikelnummer, "Name:", artikelbezeichnung, "Qty:", qty,
                      "Preis:", preis, "Umsatz:", umsatz)
                continue

            if linetype == "COMBI":
                print("COMBIDEBUG_CHILD", "SaleID:", sale_id, "ParentPosition:", line.get("parentposition"),
                      "Position:", line.get("position"), "Artikel:", artikelnummer, "Name:", artikelbezeichnung,
                      "Qty:", qty, "Preis:", preis, "Umsatz:", umsatz, "VAT:", vat_category)
                
            rec = ensure_rec(tag_dt, filiale, kasse, artikelnummer)
            rec["verkmenge"] = round2(Decimal(str(rec["verkmenge"])) + Decimal(str(qty)))
            rec["umsatz"] = round2(Decimal(str(rec["umsatz"])) + Decimal(str(umsatz)))
            if rec["warengruppe"] in (None, "", "000"):
                rec["warengruppe"] = warengruppe_global.get(artikelnummer, "000")
            if artikelbezeichnung and not rec["artikelbezeichnung"]:
                rec["artikelbezeichnung"] = artikelbezeichnung
            if preis and not rec["preis"]:
                rec["preis"] = preis
            if rec["mwst"] is None and mwst is not None:
                rec["mwst1"], rec["mwst2"], rec["mwst3"], rec["mwst"] = mwst1, mwst2, mwst3, mwst

            article_cashbox_map.setdefault((filiale, artikelnummer), kasse)
            if artikelbezeichnung:
                artikelname_map.setdefault((filiale, artikelnummer), artikelbezeichnung)
                artikelname_global.setdefault(artikelnummer, artikelbezeichnung)
            if vat_category:
                vat_map.setdefault((filiale, artikelnummer), vat_category)
                vat_global.setdefault(artikelnummer, vat_category)
            if preis:
                preis_map.setdefault((filiale, artikelnummer), preis)
                preis_global.setdefault(artikelnummer, preis)

        daily_retour = {}
        daily_ordered = {}
        daily_compare_price = {}
        daily_compare_price_global = {}

        for prop in item_daily_props:
            prop_id = str(prop.get("propertyid") or prop.get("propertyname") or prop.get("propertycode") or "").strip().lower()
            if not prop_id:
                continue
            prop_day = str(prop.get("businessday") or businessday_key)[:10]
            if prop_day != businessday_key:
                continue
            filiale = norm_filiale(prop.get("chainstoreid") or prop.get("storeid") or prop.get("store") or prop.get("filiale"))
            artikelnummer = api_artikelnummer(prop.get("itemnumber") or prop.get("itemid") or prop.get("artikelnummer"))
            if not filiale or not artikelnummer:
                continue

            raw_val = prop.get("value")
            if raw_val is None: raw_val = prop.get("numericvalue")         # in daily_props nur value
            if raw_val is None: raw_val = prop.get("decimalvalue")
            if raw_val is None: raw_val = prop.get("quantity")
            if raw_val is None: raw_val = prop.get("propertyvalue")

            key2 = (filiale, artikelnummer)
            if prop_id == "returnedquantity":
                qty = abs(round2(raw_val or 0))
                if qty:
                    daily_retour[key2] = round2(
                        Decimal(str(daily_retour.get(key2, 0.0))) + Decimal(str(qty))
                    )
            
            elif prop_id == "orderedquantity":
                qty = abs(round2(raw_val or 0))
                if qty:
                    daily_ordered[key2] = qty
            
            elif prop_id == "calcorderedquantity":
                qty = abs(round2(raw_val or 0))
                if qty and key2 not in daily_ordered:
                    daily_ordered[key2] = qty
            
            elif prop_id == "compareprice":
                price = round2(raw_val or 0)
                if price:
                    daily_compare_price[key2] = price
                    daily_compare_price_global.setdefault(artikelnummer, price)
                    
        daily_keys = set(daily_retour) | set(daily_ordered) | set(daily_compare_price)

        for filiale, artikelnummer in daily_keys:
            has_compareprice = (filiale, artikelnummer) in daily_compare_price
            has_bestellung = (filiale, artikelnummer) in daily_ordered
            has_retour = (filiale, artikelnummer) in daily_retour
            has_sale = (filiale, artikelnummer) in article_cashbox_map
            
            # Kntrolle, ob überhaupt ein Eintrag erfolgt weil Keine Bestellung, keine Retour, kein Verkauf  aber COMPAREPRICE ist vorhanden
            if has_compareprice and not has_bestellung and not has_retour and not has_sale:
                print("Artikel nicht in db weil keine Aktion - nur Preis", "Filiale:", filiale, "Artikel:", artikelnummer,
                      "ComparePrice:", daily_compare_price.get((filiale, artikelnummer)))
                continue

            kasse = article_cashbox_map.get((filiale, artikelnummer), "01")
            rec = ensure_rec(tag_dt, filiale, kasse, artikelnummer)
            sql_fb = sql_fallback_map.get(artikelnummer, {})

            if rec["warengruppe"] in (None, "", "000"):
                rec["warengruppe"] = warengruppe_global.get(artikelnummer, "000")

                sql_name = sql_fb.get("artikelbezeichnung", "")
                if sql_name:
                    print("DEBUG sql_fb used:", filiale, artikelnummer, sql_name)
                
                rec["artikelbezeichnung"] = (
                    artikelname_map.get((filiale, artikelnummer))
                    or artikelname_global.get(artikelnummer)
                    or sql_name
                    or ""
                )[:32]
            
            if not rec["preis"]:
                rec["preis"] = (
                    daily_compare_price.get((filiale, artikelnummer))
                    or preis_map.get((filiale, artikelnummer))
                    or daily_compare_price_global.get(artikelnummer)
                    or preis_global.get(artikelnummer)
                    or sql_fb.get("preis", 0.0)
                    or 0.0
                )

            vat_category = vat_map.get((filiale, artikelnummer)) or vat_global.get(artikelnummer) or ""
            if vat_category and rec["mwst"] is None:
                rec["mwst1"], rec["mwst2"], rec["mwst3"], rec["mwst"] = self.get_vat_fields(vat_category)
            elif rec["mwst"] is None and sql_fb:
                rec["mwst1"] = str(sql_fb.get("mwst1") or "0")
                rec["mwst2"] = str(sql_fb.get("mwst2") or "0")
                rec["mwst3"] = str(sql_fb.get("mwst3") or "0")
                rec["mwst"] = sql_fb.get("mwst")

            rec["retour"] = round2(Decimal(str(rec["retour"])) + Decimal(str(daily_retour.get((filiale, artikelnummer), 0.0))))
            rec["bestellmenge"] = round2(Decimal(str(rec["bestellmenge"])) + Decimal(str(daily_ordered.get((filiale, artikelnummer), 0.0))))

        for rec in agg.values():
            if rec["warengruppe"] in (None, "", "000"):
                rec["warengruppe"] = warengruppe_global.get(rec["artikelnummer"], "000")

            # Effektiven Verkaufspreis aus Umsatz / Menge ableiten.
            # ComparePrice nur verwenden, wenn vorher kein Preis vorhanden war.
            if rec.get("verkmenge") and rec.get("umsatz"):
                try:
                    rec["preis"] = round2(Decimal(str(rec["umsatz"])) / Decimal(str(rec["verkmenge"])))
                except Exception:
                    pass

        ins = err = 0
        for rec in agg.values():
            result = self.upsert(rec)
            if result == "I":
                ins += 1
            else:
                err += 1

        self.conn.commit()
        common.LogBuch(f"Artikelumsatz: {businessday_key} Insert={ins} Fehler={err}", "debug")
        common.LogBuch("Artikelumsatzbericht erfolgreich erstellt", "")


def artikelumsatz(businessday, debug=False):
    common.LogBuch(f"Start Bericht für Datum {businessday} Version {VERSION}")
    api = SamuelsonAPI()
    importer = UmsatzImporter(api)

    try:
        journal_headers = api.get_journal_headers(businessday)
        if not journal_headers:
            common.LogBuch(f"Keine Verkaufsdaten für {businessday} gefunden.", "warnung")
            return

        store_ids = sorted({
            norm_filiale(h.get("storeid") or h.get("chainstoreid"))
            for h in journal_headers
            if h.get("storeid") or h.get("chainstoreid")
        })

        importer.process(businessday, store_ids)

    except Exception as e:
        common.LogBuch(f"Unerwarteter Fehler: {e}", "kritisch")
        if common.conn:
            try:
                common.conn.rollback()
            except Exception:
                pass
        raise


if __name__ == "__main__":
    import sys

    debug = False
    # debug = True
    if debug:
        artikelumsatz("2026-03-07", debug=debug)
        sys.exit()

    if len(sys.argv) > 1:
        start_date = datetime.strptime(sys.argv[1], "%Y-%m-%d").date()
    else:
        start_date = date.today() - timedelta(days=1)

    end_date = date.today() - timedelta(days=1)

    current = start_date
    while current <= end_date:
        businessday = current.strftime("%Y-%m-%d")
        try:
            artikelumsatz(businessday, debug=debug)
        except Exception as e:
            common.LogBuch(f"Fehler bei {businessday}: {e}", "kritisch")
        current += timedelta(days=1)

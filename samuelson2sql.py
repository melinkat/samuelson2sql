#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
samuelson2sql.py - Master-Skript für Samuelson Berichte
========================================================

Anforderung:
- Batch-Modus (mit --batch): ohne GUI, Controller bekommt die geparsten Argumente.
- GUI-Modus (ohne --batch): keine CLI-Argumente verwenden; immer --all;
  Datum wird per 'wx.adv.DatePickerCtrl' ausgewählt und an Controller übergeben.

Optionen (Batch):
    --all
    --warengruppe
    --frequenz
    --artikelfrequenz
    --transaktion
    --kassierer
    --umsatz
    --date YYYY-MM-DD
    --batch
2026-02-22 Version 1.2
2026-02-25 V 1.3  Debug ausgaben geändert - Jedes Modul hat im Kopf DEBUG = False
"""

import common
import os
import sys
import argparse
import time
import threading
from datetime import datetime, timedelta
import wx
import wx.adv
VERSION = "1.3"

# Diese Module bleiben extern und werden hier nur importiert
try:
    from warengruppenimport import warengruppenimport
    from frequenzbericht import frequenzbericht
    from artikelfrequenzbericht import artikelfrequenzbericht
    from transaktionsbericht import transaktionsbericht
    from kassiererbericht import kassiererbericht
    from artikelumsatz import artikelumsatz
except ImportError as e:
    print(f"⚠️  Fehler beim Importieren der Module: {e}")
    print("Bitte stellen Sie sicher, dass alle Berichtsmodule im gleichen Ordner vorhanden sind.")
    # Fallbacks definieren (damit Variablen existieren)
    warengruppenimport = None
    frequenzbericht = None
    artikelfrequenzbericht = None
    transaktionsbericht = None
    kassiererbericht = None
    artikelumsatz = None

    sys.exit(1)

fehler_warnung = 0
fehler_kritisch = 0


def parse_arguments():
    """Parse die Kommandozeilenargumente (nur für Batch)."""
    parser = argparse.ArgumentParser(
        description='Führt verschiedene Berichte für Samuelson aus.',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__
    )

    report_group = parser.add_argument_group('Berichte')
    report_group.add_argument('--all', action='store_true', help='Alle Berichte ausführen')
    report_group.add_argument('--warengruppe', action='store_true', help='Warengruppenbericht ausführen')
    report_group.add_argument('--frequenz', action='store_true', help='Frequenzbericht ausführen')
    report_group.add_argument('--artikelfrequenz', action='store_true', help='Artikelfrequenzbericht ausführen')
    report_group.add_argument('--transaktion', action='store_true', help='Transaktionsbericht ausführen')
    report_group.add_argument('--kassierer', action='store_true', help='Kassiererbericht ausführen')
    report_group.add_argument('--umsatz', action='store_true', help='Artikelumsatzbericht ausführen')

    parser.add_argument(
        '--date',
        help='Datum im Format YYYY-MM-DD (Batch: Standard = gestern)',
        default=None
    )

    parser.add_argument('--batch', action='store_true', help='Batchmodus ohne GUI')

    return parser.parse_args()


def FlagDatei(aktion: str):
    """Erzeugt oder löscht eine Flag-Datei, die anzeigt, ob ein Import läuft."""
    import os
    import common

    flagdateipfad = common.GetProfile("FlagDateiPfad", ".")

    if not os.path.isabs(flagdateipfad):
        flagdateipfad = os.path.join(common.BASE_PATH, flagdateipfad)

    os.makedirs(flagdateipfad, exist_ok=True)

    flagdatei = os.path.join(flagdateipfad, "samuelson_import_laeuft.txt")

    try:
        if aktion == "ein":
            with open(flagdatei, "w", encoding="utf-8") as f:
                f.write("Import läuft\n")

        elif aktion == "aus":
            if os.path.exists(flagdatei):
                os.remove(flagdatei)

    except Exception as e:
        common.LogBuch(f"Konnte Flag-Datei nicht verarbeiten: {e}", "warnung")


def run_report(report_name, report_function, report_date: str) -> bool:
    """Führt einen einzelnen Bericht aus und fängt Fehler ab."""
    global fehler_warnung, fehler_kritisch

    #print(f"\n{'='*80}")
    #print(f"🚀 Starte {report_name.upper()}  📅 Berichtsdatum: {report_date}")
    #print("="*80)

    common.LogBuch(f"\n--------{report_name}-------------", "")

    try:
        result = report_function(report_date)

        # --- Return=False wie Fehler behandeln (aber ohne Exception) ---
        if result is False:
            msg = "Report meldete Fehler (Return=False)"
            print(f"❌ Fehler beim Ausführen von {report_name}: {msg}")
            common.LogBuch(f"{report_name}: Kritischer Fehler - {msg}", "kritisch")
            fehler_kritisch += 1
            return False

        print(f"✅ {report_name.upper()}-Bericht erfolgreich abgeschlossen")
        return True

    except Exception as e:
        print(f"❌ Fehler beim Ausführen von {report_name}: {e}")
        common.LogBuch(f"{report_name}: Kritischer Fehler - {str(e)}", "kritisch")
        fehler_kritisch += 1
        return False


def controller(args) -> int:
    """Steuert den Ablauf."""
    global fehler_warnung, fehler_kritisch
    fehler_warnung = 0
    fehler_kritisch = 0
    returncode = 0

    FlagDatei("ein")

    common.LogBuch(f"\n\n{datetime.now().strftime('%d.%m.%Y')} ------- "
                   f"Samuelson2SQL Import -- Version {VERSION} --", "")
    common.LogBuch(f"   ImportDaten vom: {args.date}", "")

    try:
        common.dboeffnen()
    except Exception as e:
        common.LogBuch(f"Fehler beim Öffnen der Datenbankverbindung: {e}", "kritisch")
        FlagDatei("aus")
        return 1

    reports = []

    if args.all:
        reports = [
            ('Warengruppen', warengruppenimport),
            ('Frequenz', frequenzbericht),
            ('Artikelfrequenz', artikelfrequenzbericht),
            ('Transaktion', transaktionsbericht),
            ('Kassierer', kassiererbericht),
            ('Artikelumsatz', artikelumsatz),
        ]
    else:
        if args.warengruppe:
            reports.append(('Warengruppen', warengruppenimport))
        if args.frequenz:
            reports.append(('Frequenz', frequenzbericht))
        if args.artikelfrequenz:
            reports.append(('Artikelfrequenz', artikelfrequenzbericht))
        if args.transaktion:
            reports.append(('Transaktion', transaktionsbericht))
        if args.kassierer:
            reports.append(('Kassierer', kassiererbericht))
        if args.umsatz:
            reports.append(('Artikelumsatz', artikelumsatz))

    if not reports:
        common.LogBuch("Keine Berichte zum Ausführen ausgewählt.", "warnung")
        FlagDatei("aus")
        return 1

    #print(f"\n{'='*80}")
    #print(f"📅 Berichtsdatum: {args.date}")
    print(f"📋 Auszuführende Berichte: {', '.join([r[0] for r in reports])}")
    #print("="*80 + "\n")

    success_count = 0
    error_count = 0
    for report_name, report_function in reports:
        if run_report(report_name, report_function, args.date):
            success_count += 1
        else:
            error_count += 1

    FlagDatei("aus")

    print("\n" + "="*80)
    print("📊 Berichtsausführung abgeschlossen")
    print(f"✅ Erfolgreich: {success_count}/{len(reports)}")
    print(f"❌ Fehlgeschlagen: {len(reports) - success_count}/{len(reports)}")
    print(f"⚠️  Warnungen: {fehler_warnung}")
    print(f"❌ Kritische Fehler: {fehler_kritisch}")
    print("="*80)

    common.LogBuch(f"Daten verarbeitet! {fehler_warnung} Warnungen / {fehler_kritisch} Kritische Fehler", "")

    if fehler_warnung > 0 or fehler_kritisch > 0:
        returncode = 1

    betreff = f"Samuelson2SQL Meldung - {fehler_warnung} Warnungen / {fehler_kritisch} Kritische Fehler"
    common.MailVersenden(betreff, common.logtextkomplett)

    common.LogBuch("-------- Ende des Programms -----------------------\n\n", "")
    if error_count > 0 or fehler_kritisch > 0:
        returncode = 1
    else:
        returncode = 0

    return returncode


# -------------------------
# GUI Helpers
# -------------------------
class WxRedirect:
    """Thread-sicheres stdout->TextCtrl Redirect."""
    def __init__(self, textctrl: wx.TextCtrl):
        self.textctrl = textctrl

    def write(self, text: str):
        wx.CallAfter(self.textctrl.AppendText, text)

    def flush(self):
        pass


class MainFrame(wx.Frame):
    def __init__(self):
        super().__init__(parent=None, title=f"Samuelson2SQL {VERSION}", size=wx.Size(900, 650))

        panel = wx.Panel(self)
        vbox = wx.BoxSizer(wx.VERTICAL)

        # Menü
        menubar = wx.MenuBar()
        help_menu = wx.Menu()
        help_item = help_menu.Append(wx.ID_HELP, "Hilfe\tF1")
        about_item = help_menu.Append(wx.ID_ABOUT, "Über")
        menubar.Append(help_menu, "Hilfe")
        self.SetMenuBar(menubar)
        self.Bind(wx.EVT_MENU, self.on_help, help_item)
        self.Bind(wx.EVT_MENU, self.on_about, about_item)

        # Datumsauswahl (DatePickerCtrl)
        date_box = wx.BoxSizer(wx.HORIZONTAL)
        
        lbl = wx.StaticText(panel, label="Abrufdatum:")
        self.date_picker = wx.adv.DatePickerCtrl(
            panel,
            style=wx.adv.DP_DROPDOWN | wx.adv.DP_SHOWCENTURY
        )
        
        # Default: gestern
        yesterday = wx.DateTime.Now() - wx.TimeSpan.Days(1)   # type: ignore
        self.date_picker.SetValue(yesterday)
        
        date_box.Add(lbl, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 10)
        date_box.Add(self.date_picker, 0, wx.ALIGN_CENTER_VERTICAL)
        
        # Output-Feld
        self.output = wx.TextCtrl(
            panel,
            style=wx.TE_MULTILINE | wx.TE_READONLY | wx.HSCROLL
        )
        
        self.output.SetMinClientSize(wx.Size(-1, 300))   # <<< WICHTIG für Windows!

        self._orig_stdout = sys.stdout
        sys.stdout = WxRedirect(self.output)
        
        # Buttons
        button_box = wx.BoxSizer(wx.HORIZONTAL)
        
        self.btn_start = wx.Button(panel, label="Start")
        self.btn_help = wx.Button(panel, label="Hilfe")
        self.btn_exit = wx.Button(panel, label="Exit")
        
        button_box.Add(self.btn_start, 0, wx.ALL, 8)
        button_box.Add(self.btn_help, 0, wx.ALL, 8)
        button_box.Add(self.btn_exit, 0, wx.ALL, 8)
        
        # ---------- Layout zusammenbauen ----------
        
        vbox.Add(date_box, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 10)
        vbox.Add(self.output, 1, wx.EXPAND | wx.ALL, 10)
        vbox.Add(button_box, 0, wx.ALIGN_CENTER | wx.BOTTOM, 10)
        
        panel.SetSizer(vbox)
        panel.Layout()
        self.Layout()

        self.btn_start.Bind(wx.EVT_BUTTON, self.on_start)
        self.btn_help.Bind(wx.EVT_BUTTON, self.on_help)
        self.btn_exit.Bind(wx.EVT_BUTTON, self.on_exit)

        self.Bind(wx.EVT_CHAR_HOOK, self.on_key)
        self.Bind(wx.EVT_CLOSE, self.on_close)

        self.Show()

    def _get_date_str(self) -> str:
        dt: wx.DateTime = self.date_picker.GetValue()
        # wx.DateTime -> Python datetime
        py_dt = datetime(dt.GetYear(), dt.GetMonth() + 1, dt.GetDay())
        return py_dt.strftime("%Y-%m-%d")

    def on_start(self, event):
        # GUI-Modus: immer --all, nur Datum aus GUI
        report_date = self._get_date_str()

        class GuiArgs:
            # Controller erwartet diese Attribute
            batch = False
            all = True
            warengruppe = False
            frequenz = False
            artikelfrequenz = False
            transaktion = False
            kassierer = False
            umsatz = False
            date = report_date

        self.btn_start.Disable()
        print(f"\nStarte Controller (GUI) – Datum: {report_date} – Option: --all\n")

        def worker():
            try:
                rc = controller(GuiArgs())
                # print(f"\nReturncode: {rc}\n")
            finally:
                wx.CallAfter(self.btn_start.Enable)

        threading.Thread(target=worker, daemon=True).start()

    def on_help(self, event):
        help_text = (
            "Samuelson2SQL – Hilfe\n\n"
            "GUI-Modus:\n"
            "- Es wird immer die Option --all ausgeführt.\n"
            "- Das Abrufdatum wird oben per Kalender ausgewählt.\n"
            "- Start startet den Import.\n\n"
            "Batch-Modus:\n"
            "Samuelson2sql --batch   bei kein Datum -> gestern\n"
            "samuelson2sql --all --date 2025-11-26 --batch   oder\n"
            "samuelson2sql --transaktion --date 2025-11-26 --batch\n"
            "für Taskplaner: python C:\\scripts\\samuelson2sql.py --all --date 2025-11-26 --batch\n"
        
              '''Optionen:
            --all           Alle Berichte ausführen
            --warengruppe   Warengruppenbericht ausführen
            --frequenz      Frequenzbericht ausführen
            --artikelfrequenz   Artikelfrequenzbericht ausführen
            --transaktion   Transaktionsbericht ausführen
            --kassierer     Kassiererimport ausführen
            --umsatz        Artikelumsatzbericht ausführen
            --date          Datum im Format YYYY-MM-DD (Standard: gestern)
            --batch         Batchmodus ohne GUI - nimmt automatisch gestern
            --help          Diese Hilfe anzeigen"'''
            
            "- Start mit --batch.\n"
            "- Es gelten die übergebenen Argumente (z.B. --transaktion, --all).\n"
            "- Ohne --date wird automatisch gestern verwendet.\n\n"
            "Datumsformat (Batch): YYYY-MM-DD\n"
        )
        dlg = wx.MessageDialog(self, help_text, "Hilfe", wx.OK | wx.ICON_INFORMATION)
        dlg.ShowModal()
        dlg.Destroy()

    def on_about(self, event):
        about_text = (
            f"Samuelson2SQL\n"
            f"Version {VERSION}\n\n"
            "POS → SQL Reporting Tool\n"
        )
        dlg = wx.MessageDialog(self, about_text, "Über Samuelson2SQL", wx.OK | wx.ICON_INFORMATION)
        dlg.ShowModal()
        dlg.Destroy()

    def on_exit(self, event):
        self.Close()

    def on_key(self, event):
        if event.GetKeyCode() == wx.WXK_F1:
            self.on_help(None)
        else:
            event.Skip()

    def on_close(self, event):
        # stdout wiederherstellen
        try:
            sys.stdout = self._orig_stdout
        except Exception:
            pass
        event.Skip()
#  Hilfsfunktion zum .ini Test
def get_exe_dir():
    if getattr(sys, 'frozen', False):
        return os.path.dirname(sys.executable)
    else:
        return os.path.dirname(os.path.abspath(__file__))


def log_to_file(base_path: str, msg: str):
    log_path = os.path.join(base_path, "samuelson2sql_error.log")
    with open(log_path, "a", encoding="utf-8") as f:
        f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S}  {msg}\n")


def main():
    BASE_PATH = get_exe_dir()
    ini_path = os.path.join(BASE_PATH, "samuelson2sql.ini")

    if not os.path.isfile(ini_path):
        msg = f"Konfigurationsfehler: samuelson2sql.ini fehlt. Erwarteter Pfad: {ini_path}"

        # Batch-Modus: KEIN wx, weil oft nicht interaktiv + keine Konsole bei --noconsole
        if "--batch" in sys.argv:
            log_to_file(BASE_PATH, msg)
            sys.exit(1)

        # GUI-Modus: Popup anzeigen
        import wx
        app = wx.App(False)
        wx.MessageBox(
            "Die Datei samuelson2sql.ini wurde nicht gefunden!\n\n"
            f"Erwarteter Pfad:\n{ini_path}\n\n"
            "Details wurden in samuelson2sql_error.log geschrieben.",
            "Konfigurationsfehler",
            wx.OK | wx.ICON_ERROR
        )
        log_to_file(BASE_PATH, msg)
        sys.exit(1)

    # Batch-Erkennung: nur wenn explizit --batch (alles andere = GUI, ignoriert Args)
    if "--batch" in sys.argv:
        args = parse_arguments()
    
        # Batch: wenn kein Datum angegeben dann gestern
        if not getattr(args, "date", None):
            args.date = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")
    
        # Batch: Standard = --all, falls kein Report-Flag gesetzt
        if args.batch and not any([
            args.all,
            args.warengruppe,
            args.frequenz,
            args.artikelfrequenz,
            args.transaktion,
            args.kassierer,
            args.umsatz,
        ]):
            args.all = True
    
        rc = controller(args)
        time.sleep(1)
        sys.exit(rc)

    # GUI: keine CLI-Argumente verwenden
    import wx
    app = wx.App(False)
    MainFrame()
    app.MainLoop()


if __name__ == "__main__":
    main()

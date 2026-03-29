"""
SFTP Auto-Updater (PyInstaller-kompatibel)
==========================================
Lädt eine ZIP-Datei (samuelson2sql.zip von einem SFTP-Server und ersetzt/aktualisiert
lokale Dateien im Zielverzeichnis.
Wenn im der .zip eine lesen.txt vorhanden ist, wird dieser text per mail verschickt

Kompilierung mit PyInstaller:
    pyinstaller --onefile --name updater sftp_updater.py

Verwendung:
    updater.exe --target "C:\ zielverzeichnis\MeinProgramm"   ohne Parameter: aktueller Ordner
"""

import os
import sys
import shutil
import tempfile
import zipfile
import re
import argparse
from pathlib import Path
from datetime import datetime
import paramiko
import common


# ============================================================================
# HILFSFUNKTION FÜR PYINSTALLER
# ============================================================================

def get_base_path() -> Path:
    """
    Gibt den Basis-Pfad zurück - funktioniert sowohl als Script als auch als EXE.
    Bei PyInstaller-EXE: Verzeichnis der EXE-Datei
    Bei Script: Verzeichnis des Scripts
    """
    if getattr(sys, 'frozen', False):
        # Läuft als kompilierte EXE (PyInstaller)
        return Path(sys.executable).parent
    else:
        # Läuft als Python-Script
        return Path(__file__).parent


def get_resource_path(relative_path: str) -> Path:
    """
    Gibt den Pfad zu einer Ressource zurück.
    Bei PyInstaller --onefile werden Ressourcen in einen temp-Ordner entpackt.
    """
    if getattr(sys, 'frozen', False) and hasattr(sys, '_MEIPASS'):
        # PyInstaller --onefile: Ressourcen im temp-Ordner
        return Path(sys._MEIPASS) / relative_path
    else:
        return get_base_path() / relative_path


# ============================================================================
# KONFIGURATION
# ============================================================================

CONFIG = {
    # SFTP-Server Einstellungen
    "sftp_host": "ssh.strato.de",
    "sftp_port": 22,
    "sftp_username": "melinkat@melinkat.de",
    "sftp_password": "Killi123+++",
    "sftp_private_key_path": None,
    
    # Pfad zur ZIP-Datei auf dem Server
    "remote_zip_path": "/updates/samuelson2sql.zip",
}


# ============================================================================
# SFTP FUNKTIONEN
# ============================================================================

def connect_sftp(config: dict) -> tuple:
    """Stellt eine SFTP-Verbindung her."""
    transport = paramiko.Transport((config["sftp_host"], config["sftp_port"]))
    
    if config.get("sftp_private_key_path"):
        private_key = paramiko.RSAKey.from_private_key_file(config["sftp_private_key_path"])
        transport.connect(username=config["sftp_username"], pkey=private_key)
    else:
        transport.connect(username=config["sftp_username"], password=config["sftp_password"])
    
    return paramiko.SFTPClient.from_transport(transport), transport


def check_remote_file_exists(sftp: paramiko.SFTPClient, remote_path: str) -> bool:
    """Prüft, ob eine Datei auf dem SFTP-Server existiert."""
    try:
        sftp.stat(remote_path)
        return True
    except (FileNotFoundError, IOError):
        return False


def download_file(sftp: paramiko.SFTPClient, remote_path: str, local_path: str) -> bool:
    """Lädt eine Datei vom SFTP-Server herunter."""
    try:
        print(f"Lade herunter: {remote_path}")
        sftp.get(remote_path, local_path)
        return True
    except Exception as e:
        print(f"Fehler beim Download: {e}")
        return False


def rename_remote_file(sftp: paramiko.SFTPClient, remote_path: str) -> bool:
    """
    Benennt die Datei auf dem Server um (mit Download-Datum),
    damit kein erneuter Download erfolgt.
    
    Beispiel: /updates/samuelson2sql.zip -> /updates/samuelson2sql_downloaded_2026-02-22.zip
    """
    try:
        # String-Operationen fuer SFTP-Pfade (nicht Path() wegen Windows/Unix)
        date_str = datetime.now().strftime("%Y-%m-%d_%H%M%S")
        
        # Verzeichnis und Dateiname trennen (Unix-Style /)
        if "/" in remote_path:
            dir_part = remote_path.rsplit("/", 1)[0]
            file_name = remote_path.rsplit("/", 1)[1]
        else:
            dir_part = ""
            file_name = remote_path
        
        # Dateiname und Extension trennen
        if "." in file_name:
            name_part = file_name.rsplit(".", 1)[0]
            ext_part = "." + file_name.rsplit(".", 1)[1]
        else:
            name_part = file_name
            ext_part = ""
        
        # Neuer Pfad zusammensetzen
        new_name = f"{name_part}_downloaded_{date_str}{ext_part}"
        new_path = f"{dir_part}/{new_name}" if dir_part else new_name
        
        print(f"Benenne um auf Server: {file_name} -> {new_name}")
        sftp.rename(remote_path, new_path)
        print("Umbenennung erfolgreich.")
        return True
    except Exception as e:
        print(f"Warnung: Umbenennen auf Server fehlgeschlagen: {e}")
        return False


def extract_and_copy(zip_path: str, target_dir: str) -> bool:
    """Entpacktdie ZIP und kopiert alle Dateien ins Zielverzeichnis."""
    try:
        with tempfile.TemporaryDirectory() as temp_dir:
            print(f"Entpacke ZIP...")
            
            with zipfile.ZipFile(zip_path, 'r') as zip_ref:
                zip_ref.extractall(temp_dir)
            
            # Liste alle extrahierten Dateien
            extracted_files = []
            for root, dirs, files in os.walk(temp_dir):
                for file in files:
                    extracted_files.append(os.path.join(root, file))
            
            print(f"Gefundene Dateien: {len(extracted_files)}")
            
            # Kopiere alle Dateien ins Zielverzeichnis
            for file_path in extracted_files:
                rel_path = os.path.relpath(file_path, temp_dir)
                dest_path = os.path.join(target_dir, rel_path)
                
                # Zielverzeichnis erstellen falls nötig
                dest_dir = os.path.dirname(dest_path)
                os.makedirs(dest_dir, exist_ok=True)
                
                # Backup erstellen falls Datei existiert
                if os.path.exists(dest_path):
                    backup_path = dest_path + ".backup"
                    print(f"  Backup: {rel_path}")
                    shutil.copy2(dest_path, backup_path)
                
                print(f"  Kopiere: {rel_path}")
                shutil.copy2(file_path, dest_path)
            
            print(f"\nErfolgreich {len(extracted_files)} Datei(en) aktualisiert.")
            return True
            
    except Exception as e:
        print(f"Fehler beim Entpacken/Kopieren: {e}")
        return False


def read_lesen_text_from_zip(zip_path: str) -> str:
    """
    Liest eine Datei, die mit 'lesen' beginnt und auf '.txt' oder '.text' endet,
    aus einer ZIP-Datei (auch in Unterordnern).
    """
    # Regex-Erklärung:
    # .*/          -> Optionaler Pfad (Unterordner)
    # lesen        -> Muss mit 'lesen' beginnen
    # .* -> Beliebiger Text dazwischen
    # \.(txt|text) -> Endet auf .txt oder .text (case-insensitive durch re.IGNORECASE)
    pattern = re.compile(r".*/?lesen.*?\.(txt|text)$", re.IGNORECASE)

    try:
        with zipfile.ZipFile(zip_path, "r") as z:
            # Filtere alle Dateipfade im ZIP nach dem Muster
            candidates = [name for name in z.namelist() if pattern.match(name)]

            if not candidates:
                return ""

            # Ersten Treffer auslesen
            target_file = candidates[0]
            with z.open(target_file) as f:
                data = f.read()

        # Decoding-Logik bleibt gleich
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError:
            return data.decode("latin-1", errors="replace")

    except Exception:
        common.LogBuch("Fehler beim Lesen von -lesen.txt-", "warnung")
        return ""

def run_update(target_dir: str) -> tuple[int, str]:
    """
    Führt das Update durch.
    
    Returns:
        0 = Erfolg
        1 = Kein Update verfügbar
        2 = Fehler
    """
    print("=" * 50)
    print("SFTP Auto-Updater")
    print("=" * 50)
    
    target_path = Path(target_dir)
    
    if not target_path.exists():
        print(f"Fehler: Zielverzeichnis existiert nicht:\n  {target_dir}")
        return 2
    
    print(f"Ziel: {target_dir}")
    print(f"Server: {CONFIG['sftp_host']}")
    print("-" * 50)

    sftp = None
    transport = None
    update_fehlgeschlagen = "Update fehlgeschlagen"
    
    try:
        print("Verbinde mit Server...")
        sftp, transport = connect_sftp(CONFIG)
        print("Verbunden.")

        # Prüfen ob ZIP existiert
        if not check_remote_file_exists(sftp, CONFIG["remote_zip_path"]):
            print(f"\n{CONFIG['remote_zip_path']} nicht gefunden.")
            print("Kein Update verfügbar.")
            return 1,""
        
        print("Update gefunden!\n")
        
        # ZIP herunterladen
        with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as tmp_file:
            temp_zip_path = tmp_file.name
        
        if not download_file(sftp, CONFIG["remote_zip_path"], temp_zip_path):
            return 2,""
        
        print("Download abgeschlossen.\n")
        # lesen.text aus ZIP auslesen (für Mail-Body) ---
        lesen_text = read_lesen_text_from_zip(temp_zip_path)

        # Entpacken und kopieren
        if extract_and_copy(temp_zip_path, str(target_path)):
            # Nach erfolgreichem Update: Datei auf Server umbenennen
            rename_remote_file(sftp, CONFIG["remote_zip_path"])
            print("UPDATE ERFOLGREICH!")
            common.LogBuch("Updater:  Neue Version heruntergeladen", "")
            return 0, lesen_text
        else:
            return 2, update_fehlgeschlagen
        
    except paramiko.AuthenticationException:
        common.LogBuch("    UPDATER Fehler: Authentifizierung fehlgeschlagen.","warnung")
        return 2,update_fehlgeschlagen
    except paramiko.SSHException as e:
        common.LogBuch(f"UPDATER SSH-Fehler: {e}","warnung")
        return 2,update_fehlgeschlagen
    except Exception as e:
        common.LogBuch(f"UPDATER Fehler: {e}","warnung")
        return 2,update_fehlgeschlagen
    finally:
        if sftp:
            sftp.close()
        if transport:
            transport.close()


def main():
    """Hauptfunktion mit Kommandozeilenargumenten."""
    parser = argparse.ArgumentParser(description="SFTP Auto-Updater")
    parser.add_argument(
        "--target", "-t",
        type=str,
        help="Zielverzeichnis für das Update (Standard: Verzeichnis der EXE)"
    )
    
    args = parser.parse_args()
    
    # Zielverzeichnis bestimmen
    if args.target:
        target_dir = args.target
    else:
        # Standard: Verzeichnis wo die EXE liegt
        target_dir = str(get_base_path())
    
    exit_code, lesen_text = run_update(target_dir)
    if exit_code == 0:
        subject = "Neue kakom2sql und/oder Weitere heruntergeladen"

        body = lesen_text.strip()
        if not body:
            body = "Neue kakom2sql wurde heruntergeladen (kein lesen.txt in der ZIP gefunden)."

        common.LogBuch("Updater:  Neue Version heruntergeladen", "")
        common.MailVersenden(subject, body)
    # Automatisches Beenden
    sys.exit(exit_code)


if __name__ == "__main__":
    main()

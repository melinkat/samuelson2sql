#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import pypyodbc
import common
import csv
import io
import smtplib
from datetime import datetime
from email.utils import formatdate
from email.mime.text import MIMEText
from email.header import Header

def MailVersenden(betreff: str, body: str) -> None:
    """
    Versendet den Datenbank-Export direkt an Christoph Hatscher.
    Konfiguration (Host, Login) kommt weiterhin aus der INI.
    """
    from common import GetProfile, LogBuch

    # Festgelegter Empfänger
    email_to = "christoph.hatscher@baeckerei-hatscher.de"
    email_to = "klaus@melinkat.de"
    
    smtp_host = GetProfile("SMTPHost", "")
    smtp_auth = GetProfile("smtp_authentifizierung", "1").strip()
    senden_from = GetProfile("Absender", "export@baeckerei-hatscher.de")

    try:
        msg = MIMEText(body, "plain", "utf-8")
        msg["From"] = senden_from
        msg["To"] = email_to
        msg["Date"] = formatdate()
        msg["Subject"] = Header(betreff, "utf-8")

        smtp_user = GetProfile("SMTPLogin", "")
        smtp_pass = GetProfile("SMTPPass", "")

        if smtp_auth == "1":
            session = smtplib.SMTP_SSL(smtp_host)
            if smtp_user:
                session.login(smtp_user, smtp_pass)
        else:
            session = smtplib.SMTP(smtp_host)
            if smtp_user:
                session.login(smtp_user, smtp_pass)

        session.sendmail(senden_from, email_to, msg.as_string())
        session.quit()
        LogBuch(f"Export-Mail erfolgreich an {email_to} gesendet.", "")

    except Exception as ex:
        LogBuch(f"Fehler beim Mailversand: {repr(ex)}", "kritisch")

def get_table_info(cursor, table_name):
    """Extrahiert die SQL-Struktur der Tabelle."""
    # Wir nutzen sys.columns für präzise Typ-Informationen im SQL Server
    sql = f"""
        SELECT c.name, t.name, c.max_length
        FROM sys.columns c
        JOIN sys.types t ON c.user_type_id = t.user_type_id
        WHERE c.object_id = OBJECT_ID('{table_name}')
    """
    cursor.execute(sql)
    res = "STRUKTUR DER TABELLE:\n"
    res += f"{'Feldname':<20} | {'Datentyp':<12} | {'MaxLen'}\n"
    res += "-" * 50 + "\n"
    for row in cursor.fetchall():
        res += f"{str(row[0]):<20} | {str(row[1]):<12} | {str(row[2])}\n"
    return res

from datetime import datetime
import pypyodbc
import common

def export_und_versand(datum_str):
    """Liest Struktur + Daten und triggert den Versand."""

    # 1. Datum korrekt in datetime umwandeln (ISO oder deutsches Format)
    try:
        # Versuch: ISO-Format YYYY-MM-DD
        datum = datetime.strptime(datum_str, "%Y-%m-%d")
    except ValueError:
        # Fallback: deutsches Format DD.MM.YYYY
        datum = datetime.strptime(datum_str, "%d.%m.%Y")

    server = common.GetProfile("Server", "localhost\\sqlexpress")
    database = common.GetProfile("DatabaseArbeitszeit", "TC_Hatscher")
    table = "TC_Hatscher.tc.Zeitkontenbuchungen"

    conn_str = (
        f"Driver={{SQL Server}};"
        f"SERVER={server};"
        f"DATABASE={database};"
        f"trusted_connection=yes"
    )

    try:
        conn = pypyodbc.connect(conn_str)
        cursor = conn.cursor()

        # 2. Struktur auslesen
        struktur = get_table_info(cursor, table)

        # 3. Daten abfragen – mit Bereinigung problematischer Datumswerte
        sql_data = f"""
            SELECT 
                Mitarbeiternummer,
                Kostenstelle,
                CASE WHEN RealIn < '1900-01-01' THEN NULL ELSE RealIn END AS RealIn,
                CASE WHEN Zuordnungsdatum < '1900-01-01' THEN NULL ELSE Zuordnungsdatum END AS Zuordnungsdatum,
                Zeitkontonummer
            FROM {table}
            WHERE Zeitkontonummer = 1
              AND Zuordnungsdatum = ?
              AND Kostenstelle NOT IN ('94', '100', '150', '800')
        """

        cursor.execute(sql_data, (datum,))
        rows = cursor.fetchall()

        # 4. Falls du später Versand/Export machst, kannst du hier weitermachen
        return struktur, rows

    except Exception as e:
        return f"Fehler beim Export: {e}"

    finally:
        try:
            conn.close()
        except:
            pass

        # In CSV Buffer schreiben
        output = io.StringIO()
        writer = csv.writer(output, delimiter=';')
        writer.writerow(['Mitarbeiternummer', 'Kostenstelle', 'RealIn', 'Zuordnungsdatum', 'Zeitkontonummer'])
        for r in rows:
            writer.writerow(list(r))
        
        csv_content = output.getvalue()

        # 3. Mail versenden
        mail_body = (
            f"Datenbank-Export für Datum: {datum_str}\n"
            f"Erstellt am: {datetime.now().strftime('%d.%m.%Y %H:%M:%S')}\n\n"
            f"{struktur}\n\n"
            f"DATEN-AUSZUG (CSV):\n"
            f"{csv_content}"
        )

        MailVersenden(f"Auszug TC_Hatscher {datum_str}", mail_body)
        
        print("Vorgang abgeschlossen.")


if __name__ == "__main__":
    # Beispiel für den Aufruf
    export_und_versand("2026-03-19")
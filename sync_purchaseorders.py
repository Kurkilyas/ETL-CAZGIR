import pyodbc
import mysql.connector
import configparser
import logging
from datetime import datetime
import os
from decimal import Decimal, InvalidOperation

# --- LOGLAMA AYARLARI ---
def setup_logging():
    log_dir = 'logs'
    os.makedirs(log_dir, exist_ok=True)
    log_file_path = os.path.join(log_dir, 'purchase_orders.log') 
    log_formatter = logging.Formatter('%(asctime)s - %(levelname)s - %(message)s')

    root_logger = logging.getLogger()
    root_logger.setLevel(logging.INFO)

    if root_logger.hasHandlers():
        root_logger.handlers.clear()

    file_handler = logging.FileHandler(log_file_path, mode='a', encoding='utf-8')
    file_handler.setFormatter(log_formatter)
    root_logger.addHandler(file_handler)

    console_handler = logging.StreamHandler()
    console_handler.setFormatter(log_formatter)
    root_logger.addHandler(console_handler)

# --- CONFIG OKUMA ---
def read_config():
    try:
        config = configparser.ConfigParser()
        if not os.path.exists('config.ini'):
            logging.error("config.ini dosyası bulunamadı!")
            return None
        config.read('config.ini')
        return config
    except Exception as e:
        logging.error(f"Config okuma hatası: {e}")
        return None

# --- MSSQL VERİ ÇEKME ---
def extract_purchase_orders_from_mssql(config):
    sql_query = """
    SELECT
        TBLSIPHAREKET.STOKKODU,
        TBLCARI.FIRMAADI,
        TBLSIPBASLIK.BELGENO AS SiparisBelgeNo,
        TBLSIPBASLIK.TARIH AS BelgeTarihi,
        TBLSIPHAREKET.ACIKLAMA AS SatirAciklamasi,
        ISNULL(SUM(TBLSIPHAREKET.MIKTAR)/COUNT(TBLSIPHAREKET.IND),0) AS MIKTAR,
        FLOOR(CAST(GETDATE() AS FLOAT)) - CAST(TBLSIPHAREKET.TERMIN AS FLOAT) AS TeslimSuresi,
        TBLPERSONEL.KODU AS MusteriTemsilcisi,
        ISNULL(sum(TBLSIPARISLINKS.GIDEN),0) AS GELEN,
        CASE 
            WHEN ISNULL(SUM(TBLSIPHAREKET.MIKTAR)/COUNT(TBLSIPHAREKET.IND),0) - ISNULL(sum(TBLSIPARISLINKS.GIDEN),0) < 0 THEN 0
            ELSE ISNULL(SUM(TBLSIPHAREKET.MIKTAR)/COUNT(TBLSIPHAREKET.IND),0) - ISNULL(sum(TBLSIPARISLINKS.GIDEN),0)
        END AS KALAN,
        TBLSIPHAREKET.IND AS SourceLineID,
        TBLSIPHAREKET.TERMIN
    FROM F0102D0013TBLVERSIPLIST AS TBLSIPLIST
    LEFT JOIN F0102D0013TBLVERSIPHAREKET AS TBLSIPHAREKET ON TBLSIPHAREKET.IND = TBLSIPLIST.SATIRNO
    LEFT JOIN F0102D0013TBLVERSIPBASLIK AS TBLSIPBASLIK ON TBLSIPBASLIK.IND = TBLSIPHAREKET.EVRAKNO
    LEFT JOIN F0102D0013TBLVERSIPARISLINKS AS TBLSIPARISLINKS ON TBLSIPLIST.IND = TBLSIPARISLINKS.SIPLISTLINE
    LEFT JOIN F0102TBLSTOKLAR AS TBLSTOKLAR ON TBLSTOKLAR.IND = TBLSIPHAREKET.STOKNO
    LEFT JOIN F0102TBLDEPOLAR AS TBLDEPOLAR ON TBLDEPOLAR.IND = TBLSIPHAREKET.DEPO
    LEFT JOIN F0102TBLCARI AS TBLCARI ON TBLCARI.IND = TBLSIPBASLIK.FIRMANO
    LEFT JOIN F0102TBLPERSONEL AS TBLPERSONEL ON TBLPERSONEL.IND = TBLCARI.PERSONELNO
    WHERE 
        TBLSIPHAREKET.STOKTIPI NOT IN (7,9,25,30) 
        AND TBLSIPBASLIK.AK=0 
        AND TBLSIPBASLIK.TARIH >= '2025-01-01' 
        AND TBLSIPBASLIK.IPTAL = 0
        AND (TBLSIPHAREKET.STOKKODU LIKE 'F0%' OR TBLSIPHAREKET.STOKKODU LIKE 'F1%' OR TBLSIPHAREKET.STOKKODU LIKE 'F2%') -- YENİ EKLENEN ŞART
    GROUP BY
        TBLSIPHAREKET.IND, TBLSIPARISLINKS.SIPLISTLINE, TBLSIPHAREKET.FIRMANO, TBLSIPHAREKET.STOKKODU,
        TBLSIPHAREKET.BARKOD, TBLSIPHAREKET.MALINCINSI, TBLSIPHAREKET.TERMIN, TBLSIPHAREKET.ACIKLAMA,
        TBLSIPHAREKET.STOKNO, TBLSIPHAREKET.BIRIM, TBLSIPHAREKET.STOKTIPI, TBLSIPHAREKET.AFIYATI,
        TBLSIPBASLIK.IND, TBLSIPBASLIK.TARIH, TBLSIPBASLIK.BELGENO, TBLSIPBASLIK.IPTAL, TBLSIPBASLIK.KUR,
        TBLSIPBASLIK.OZELKOD1, TBLSIPBASLIK.OZELKOD2, TBLSIPBASLIK.OZELKOD3, TBLSIPBASLIK.OZELKOD4,
        TBLSIPBASLIK.OZELKOD5, TBLSIPBASLIK.OZELKOD6, TBLSIPBASLIK.OZELKOD7, TBLSIPBASLIK.OZELKOD8,
        TBLSIPBASLIK.OZELKOD9, TBLSTOKLAR.STATUS, TBLSTOKLAR.IND, TBLSTOKLAR.KOD1, TBLSTOKLAR.KOD2,
        TBLSTOKLAR.KOD3, TBLSTOKLAR.KOD4, TBLSTOKLAR.KOD5, TBLSTOKLAR.KOD6, TBLSTOKLAR.KOD7,
        TBLSTOKLAR.KOD8, TBLSTOKLAR.KOD9, TBLSTOKLAR.KOD10, TBLSTOKLAR.URETICI, TBLCARI.FIRMAADI,
        TBLCARI.FIRMAKODU, TBLCARI.FIRMATIPI, TBLPERSONEL.KODU, TBLCARI.KOD1, TBLCARI.KOD2,
        TBLCARI.KOD3, TBLCARI.KOD4, TBLCARI.KOD5, TBLDEPOLAR.DEPOKODU, TBLDEPOLAR.DEPOADI,
        TBLSIPBASLIK.ARATOPLAM, TBLSIPBASLIK.ALT1, TBLSIPBASLIK.ALT2, TBLSIPBASLIK.ALT3,
        TBLSIPBASLIK.ALT4, TBLSIPBASLIK.KDVISK, TBLSIPHAREKET.GERCEKTOPLAM, TBLSTOKLAR.OTVORANSAL,
        TBLSIPHAREKET.MIKTAR, TBLSIPHAREKET.OTV 
    HAVING 
        (ISNULL(SUM(TBLSIPHAREKET.MIKTAR)/COUNT(TBLSIPHAREKET.IND),0) - ISNULL(sum(TBLSIPARISLINKS.GIDEN),0)) > 0
    """
    try:
        cfg = config['MSSQL']
        conn_str = f"DRIVER={cfg['driver']};SERVER={cfg['server']};DATABASE={cfg['database']};"
        if cfg.getboolean('trusted_connection', False):
            conn_str += "TRUSTED_CONNECTION=yes;"
        else:
            conn_str += f"UID={cfg['username']};PWD={cfg['password']};"
            
        logging.info("MSSQL bağlantısı kuruluyor...")
        with pyodbc.connect(conn_str) as conn:
            cursor = conn.cursor()
            cursor.execute(sql_query)
            rows = cursor.fetchall()
            logging.info(f"MSSQL: {len(rows)} adet sipariş satırı çekildi.")
            return rows
    except Exception as e:
        logging.error(f"MSSQL Hatası: {e}")
        return None

# --- MYSQL SENKRONİZASYONU ---
def sync_purchase_orders_to_mysql(config, mssql_rows):
    data_for_mysql_upsert = []
    source_keys = set()

    if mssql_rows is None: mssql_rows = []
    
    for row in mssql_rows:
        try:
            source_line_id = int(row.SourceLineID)
            
            clean_stock = row.STOKKODU.strip() if row.STOKKODU else None
            clean_firm = row.FIRMAADI.strip() if row.FIRMAADI else None
            clean_doc = row.SiparisBelgeNo.strip() if row.SiparisBelgeNo else None
            clean_agent = row.MusteriTemsilcisi.strip() if row.MusteriTemsilcisi else None
            
            total_qty = round(Decimal(str(row.MIKTAR or '0')), 2)
            incoming_qty = round(Decimal(str(row.GELEN or '0')), 2)
            remaining_qty = round(Decimal(str(row.KALAN or '0')), 2)
            
            delivery_days_int = 0
            if row.TeslimSuresi is not None:
                try:
                    delivery_days_int = int(float(row.TeslimSuresi))
                except ValueError:
                    delivery_days_int = 0

            # TBLSIPHAREKET.TERMIN -> delivery_date
            delivery_date_val = row.TERMIN if row.TERMIN else None
            document_date_val = row.BelgeTarihi if row.BelgeTarihi else None

            # Tuple sırası SQL INSERT sırasıyla tam eşleşmeli
            data_for_mysql_upsert.append((
                source_line_id,    # 1.  source_line_id
                clean_stock,       # 2.  stock_code
                clean_firm,        # 3.  firm_name
                clean_doc,         # 4.  purchase_order_document_no
                document_date_val, # 5.  document_date
                row.SatirAciklamasi, # 6.  description
                total_qty,         # 7.  total_count
                delivery_days_int, # 8.  delivery_time (Kalan Gün)
                clean_agent,       # 9.  customer_agent
                incoming_qty,      # 10. incoming_amount
                remaining_qty,     # 11. remaning_amount
                delivery_date_val  # 12. delivery_date (Gerçek Tarih)
            ))
            
            source_keys.add(source_line_id)
        except Exception as e:
            logging.warning(f"Veri dönüştürme hatası (ID: {getattr(row, 'SourceLineID', '?')}): {e}")
            continue

    upsert_query = """
    INSERT INTO PurchaseOrders 
    (
        source_line_id,
        stock_code,
        firm_name,
        purchase_order_document_no,
        document_date,
        description,
        total_count,
        delivery_time, 
        customer_agent,
        incoming_amount,
        remaning_amount,
        delivery_date
    )
    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
    ON DUPLICATE KEY UPDATE
        stock_code = VALUES(stock_code),
        firm_name = VALUES(firm_name),
        purchase_order_document_no = VALUES(purchase_order_document_no),
        document_date = VALUES(document_date),
        description = VALUES(description),
        total_count = VALUES(total_count),
        delivery_time = VALUES(delivery_time),
        customer_agent = VALUES(customer_agent),
        incoming_amount = VALUES(incoming_amount),
        remaning_amount = VALUES(remaning_amount),
        delivery_date = VALUES(delivery_date);
    """
    # source_line_id (ID) UPDATE kısmında olmaz, çünkü o arama anahtarıdır.

    conn = None 
    try:
        cfg = config['MYSQL']
        conn = mysql.connector.connect(
            host=cfg['host'], database=cfg['database'],
            user=cfg['user'], password=cfg['password']
        )
        cursor = conn.cursor()
        
        # DELETE İşlemi (Kaynaktan silinenleri hedeften sil)
        cursor.execute("SELECT source_line_id FROM PurchaseOrders")
        target_keys = {row[0] for row in cursor.fetchall() if row[0]}
        keys_to_delete = target_keys - source_keys
        if keys_to_delete:
            logging.info(f"{len(keys_to_delete)} adet silinecek kayıt bulundu.")
            cursor.executemany("DELETE FROM PurchaseOrders WHERE source_line_id = %s", [(k,) for k in keys_to_delete])
        
        # UPSERT İşlemi (Ekle/Güncelle)
        if data_for_mysql_upsert:
            logging.info(f"{len(data_for_mysql_upsert)} kayıt işleniyor...")
            cursor.executemany(upsert_query, data_for_mysql_upsert)
            
        conn.commit()
        logging.info("Senkronizasyon tamamlandı.")
            
    except Exception as e:
        logging.error(f"MySQL Hatası: {e}")
        if conn: conn.rollback()
    finally:
        if conn and conn.is_connected():
            conn.close()

def main():
    setup_logging()
    start = datetime.now()
    config = read_config()
    if config:
        data = extract_purchase_orders_from_mssql(config)
        if data is not None:
            sync_purchase_orders_to_mysql(config, data)
    logging.info(f"İşlem süresi: {datetime.now() - start}")

if __name__ == "__main__":
    main()
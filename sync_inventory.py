import pyodbc
import mysql.connector
import configparser
import logging
import os
from datetime import datetime
from decimal import Decimal

# --- LOGLAMA AYARLARI ---
log_dir = 'logs'
if not os.path.exists(log_dir):
    os.makedirs(log_dir)

log_filename = os.path.join(log_dir, f'sync_materials_{datetime.now().strftime("%Y%m%d")}.log')

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler(log_filename, encoding='utf-8'),
        logging.StreamHandler()
    ]
)

def read_config():
    """config.ini dosyasını okur."""
    try:
        config = configparser.ConfigParser()
        config.read('config.ini')
        return config
    except Exception as e:
        logging.error(f"Config dosyası okunamadı (config.ini): {e}")
        return None

def extract_from_mssql(config):
    """
    Kaynak MSSQL veritabanından stok verilerini çeker.
    LEFT JOIN kullanarak envanteri olmayanları da (0 olarak) getirir.
    """
    
    sql_query = """
    ;WITH STOKLAR AS
    (
        SELECT
            STK.IND
            ,STK.STOKKODU
            ,STK.MALINCINSI
            ,STK.KOD2
            ,STK.RAFOMRU
            ,TBLBIRIMLEREX.BIRIMADI
        FROM F0102TBLSTOKLAR AS STK WITH (NOLOCK)
        LEFT JOIN F0102TBLBIRIMLEREX AS TBLBIRIMLEREX WITH (NOLOCK) ON STK.BIRIMEX = TBLBIRIMLEREX.IND
        WHERE STK.IND >= 100
          AND STK.STOKTIPI IN (3,18) 
          AND ISNULL(STK.STATUS, 0) <> 2
          AND LEN(STK.STOKKODU) <= 50
          AND (STK.STOKKODU LIKE 'F0%' OR STK.STOKKODU LIKE 'F1%' OR STK.STOKKODU LIKE 'F2%')
    )
    ,ENVANTER AS
    (
        SELECT
            ENV.STOKNO
            ,SUM(ENV.ENVANTER) AS KALAN
        FROM F0102D0013TBLDEPOENVANTER AS ENV WITH (NOLOCK)
        WHERE ENV.DEPO in (100,503) 
        GROUP BY ENV.STOKNO
    )
    SELECT
        STK.STOKKODU,
        STK.MALINCINSI,
        STK.BIRIMADI,
        STK.KOD2,
        STK.RAFOMRU,
        ISNULL(E.KALAN, 0) AS KALAN
    FROM STOKLAR AS STK
    LEFT JOIN ENVANTER AS E ON STK.IND = E.STOKNO
    ORDER BY STK.STOKKODU;
    """
    
    try:
        cfg = config['MSSQL']
        
        if cfg.getboolean('trusted_connection', False):
            conn_str = f"DRIVER={cfg['driver']};SERVER={cfg['server']};DATABASE={cfg['database']};TRUSTED_CONNECTION=yes;"
        else:
            conn_str = f"DRIVER={cfg['driver']};SERVER={cfg['server']};DATABASE={cfg['database']};UID={cfg['username']};PWD={cfg['password']};"
            
        logging.info("MSSQL'e bağlanılıyor...")
        with pyodbc.connect(conn_str) as conn:
            cursor = conn.cursor()
            logging.info("MSSQL'den veriler çekiliyor (Extract)...")
            cursor.execute(sql_query)
            rows = cursor.fetchall() 
            logging.info(f"MSSQL'den {len(rows)} adet kayıt çekildi.")
            return rows
            
    except Exception as e:
        logging.error(f"MSSQL veri çekme hatası: {e}")
        return None

def load_to_mysql_sync(config, data):
    """
    1. MSSQL verisini MySQL'e ekler/günceller (UPSERT).
    2. MySQL'de olup MSSQL listesinde olmayanların miktarını 0 yapar (ZERO-OUT).
    """
    if data is None:
        data = []

    # --- ADIM 1: MySQL'deki Mevcut Durumu (Miktarı > 0 Olanları) Çek ---
    existing_codes = set()
    try:
        cfg = config['MYSQL']
        conn_check = mysql.connector.connect(
            host=cfg['host'], database=cfg['database'], user=cfg['user'], password=cfg['password']
        )
        cursor_check = conn_check.cursor()
        
        cursor_check.execute("SELECT stock_code FROM materials WHERE stock_quantity > 0")
        for (code,) in cursor_check:
            existing_codes.add(str(code).strip())
        
        conn_check.close()
        logging.info(f"MySQL'de şu an miktarı pozitif olan {len(existing_codes)} adet malzeme var.")

    except Exception as e:
        logging.error(f"MySQL mevcut durum okuma hatası: {e}")
        return

    # --- ADIM 2: Gelen Veriyi Hazırla ---
    upsert_query = """
    INSERT INTO materials 
    (
        stock_code, stock_name, stock_quantity, unit_id, material_group_id, lead_time_days, updated_at
    )
    VALUES (%s, %s, %s, %s, %s, %s, CURRENT_TIMESTAMP)
    ON DUPLICATE KEY UPDATE
        stock_name = VALUES(stock_name),
        stock_quantity = VALUES(stock_quantity),
        unit_id = VALUES(unit_id),
        material_group_id = VALUES(material_group_id),
        lead_time_days = VALUES(lead_time_days),
        updated_at = CURRENT_TIMESTAMP;
    """
    
    conn = None
    try:
        cfg = config['MYSQL']
        logging.info("MySQL'e bağlanılıyor (Yazma Modu)...")
        conn = mysql.connector.connect(
            host=cfg['host'], database=cfg['database'], user=cfg['user'], password=cfg['password']
        )
        cursor = conn.cursor()
        
        # Haritaları Çek
        cursor.execute("SELECT unit_name, id FROM units")
        unit_map = {str(name).strip(): int(id) for (name, id) in cursor}
        
        cursor.execute("SELECT name, id FROM materialgroup")
        material_group_map = {str(name).strip(): int(id) for (name, id) in cursor}

        # Veri Hazırlama
        data_for_mysql = []
        incoming_codes = set() 
        
        for row in data:
            clean_stock_code = row.STOKKODU.strip() if row.STOKKODU else None
            if not clean_stock_code: continue

            unit_name = row.BIRIMADI.strip() if row.BIRIMADI else None
            lead_time_days = int(row.RAFOMRU) if row.RAFOMRU else None
            kod2_value = row.KOD2.strip() if row.KOD2 else None
            
            unit_id = unit_map.get(unit_name)
            material_group_id = material_group_map.get(kod2_value)

            data_for_mysql.append((
                clean_stock_code,       # 1
                row.MALINCINSI,         # 2
                row.KALAN,              # 3
                unit_id,                # 4
                material_group_id,      # 5
                lead_time_days          # 6
            ))
            
            incoming_codes.add(clean_stock_code)

        # --- ADIM 3: Güncelleme (UPSERT) ---
        if data_for_mysql:
            logging.info(f"MySQL'e {len(data_for_mysql)} kayıt yükleniyor...")
            cursor.executemany(upsert_query, data_for_mysql)
            logging.info(f"UPSERT tamamlandı. Etkilenen satır: {cursor.rowcount}")

        # --- ADIM 4: SIFIRLAMA (Zero-Out Logic) ---
        # MySQL'de var olup (miktarı > 0), MSSQL listesinde olmayanlar
        to_zero_out = existing_codes - incoming_codes
        
        if to_zero_out:
            logging.warning(f"Dikkat: {len(to_zero_out)} adet malzemenin kaynakta olmadığı tespit edildi. Miktarları 0 yapılıyor.")
            
            zero_query = """
                UPDATE materials 
                SET stock_quantity = 0, updated_at = CURRENT_TIMESTAMP 
                WHERE stock_code = %s
            """
            zero_data = [(code,) for code in to_zero_out]
            
            cursor.executemany(zero_query, zero_data)
            logging.warning(f"{cursor.rowcount} adet malzemenin stoğu 0 olarak güncellendi.")
        else:
            logging.info("Sıfırlanacak (kaynakta kaybolan) malzeme bulunamadı.")

        conn.commit()
        logging.info("Tüm işlemler başarıyla kaydedildi.")
            
    except Exception as e:
        logging.error(f"MySQL işlem hatası: {e}")
        if conn and conn.is_connected():
            conn.rollback()
    finally:
        if conn and conn.is_connected():
            conn.close()

def main():
    logging.info("ETL Malzeme Senkronizasyon (Sync) süreci başlatıldı.")
    start_time = datetime.now()
    
    config = read_config()
    if not config:
        return

    # 1. Extract
    mssql_data = extract_from_mssql(config)
    
    # 2. Load & Sync
    if mssql_data is not None:
        load_to_mysql_sync(config, mssql_data)
    
    end_time = datetime.now()
    logging.info(f"ETL süreci tamamlandı. Toplam süre: {end_time - start_time}")

if __name__ == "__main__":
    main()
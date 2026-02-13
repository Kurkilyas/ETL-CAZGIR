import pyodbc
import mysql.connector
import configparser
import logging
from datetime import datetime
import os

# --- LOGLAMA AYARLARI (ÜRÜNLER İÇİN) ---

# Log formatını tanımla
log_formatter = logging.Formatter('%(asctime)s - %(levelname)s - %(message)s')

# 'logs' klasörünün var olduğundan emin ol
log_dir = 'logs'
os.makedirs(log_dir, exist_ok=True)

# Log dosyasının tam yolu
log_file_path = os.path.join(log_dir, 'products.log') 

# Kök logger'ı al ve seviyesini ayarla
root_logger = logging.getLogger()
root_logger.setLevel(logging.INFO)

# Önceki handler'ları temizle
if root_logger.hasHandlers():
    root_logger.handlers.clear()

# 1. Dosya İşleyici
file_handler = logging.FileHandler(log_file_path, mode='a', encoding='utf-8')
file_handler.setFormatter(log_formatter)
root_logger.addHandler(file_handler)

# 2. Konsol İşleyici
console_handler = logging.StreamHandler()
console_handler.setFormatter(log_formatter)
root_logger.addHandler(console_handler)

# --- LOGLAMA KURULUMU BİTTİ ---


def read_config():
    """config.ini dosyasını okur."""
    try:
        config = configparser.ConfigParser()
        config.read('config.ini')
        return config
    except Exception as e:
        logging.error(f"Config dosyası okunamadı (config.ini): {e}")
        return None

def extract_products_from_mssql(config):
    """
    Kaynak MSSQL veritabanından 'DEPOADI' 2 ile başlayanları ürün olarak çeker.
    """
    
    # --- KULLANICININ İSTEDİĞİ FİLTRELİ SORGUSU ---
    sql_query = """
    SELECT 
        [IND]
        ,[DEPOADI]
        ,[DEPOKODU]
        ,[ACIKLAMA]
        ,[STATUS]
    FROM [VEGADB].[dbo].[F0102TBLDEPOLAR]
    WHERE DEPOADI LIKE '2%'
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
            logging.info("MSSQL'den ürün verileri çekiliyor (Extract)...")
            cursor.execute(sql_query)
            rows = cursor.fetchall() 
            logging.info(f"MSSQL'den {len(rows)} adet ürün kaydı çekildi.")
            return rows
            
    except Exception as e:
        logging.error(f"MSSQL veri çekme hatası: {e}")
        return None

def sync_products_to_mysql(config, mssql_rows):
    """
    Çekilen veriyi MySQL 'products' tablosuna senkronize eder.
    Mapping:
      DEPOADI  -> serial_number (UNIQUE KEY olarak kabul edildi)
      DEPOKODU -> product_name
      STATUS   -> is_Active
      ACIKLAMA -> description
    """

    # --- 1. Transform Adımı ---
    data_for_mysql_upsert = []
    source_serials = set() 

    if mssql_rows is None:
        mssql_rows = [] 
    
    for row in mssql_rows:
        # TRANSFORM: STATUS -> is_Active
        is_active_flag = 0 if row.STATUS == 2 else 1
        
        # TRANSFORM: Mapping
        # DEPOADI -> serial_number
        clean_serial = row.DEPOADI.strip() if row.DEPOADI else None
        clean_ind = row.IND if row.IND else None
        # DEPOKODU -> product_name
        clean_product_name = row.DEPOKODU.strip() if row.DEPOKODU else None
        
        # ACIKLAMA -> description
        clean_desc = row.ACIKLAMA.strip() if row.ACIKLAMA else None

        if not clean_serial:
            logging.warning(f"Boş DEPOADI (Serial Number) bulundu (IND: {row.IND}). Atlanıyor.")
            continue

        data_for_mysql_upsert.append((
            clean_ind,            # 1. %s (IND)
            clean_serial,         # 1. %s (serial_number)
            clean_product_name,   # 2. %s (product_name)
            clean_desc,           # 3. %s (description)
            is_active_flag        # 4. %s (is_Active)
        ))
        
        source_serials.add(clean_serial) 

    logging.info(f"MSSQL'den {len(source_serials)} adet benzersiz seri numarası hazırlandı.")

    # --- 2. Load & Soft Delete Adımı ---
    
    # UPSERT SORGUSU
    # serial_number (DEPOADI) üzerinden eşleşme kontrol edilir.
    upsert_query = """
    INSERT INTO products 
    (
        IND,
        serial_number, 
        product_name, 
        description, 
        is_Active, 
        created_at, 
        updated_at
    )
    VALUES (%s, %s, %s, %s, %s, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
    ON DUPLICATE KEY UPDATE
        IND = VALUES(IND),
        serial_number = VALUES(serial_number),
        product_name = VALUES(product_name),
        description = VALUES(description),
        is_Active = VALUES(is_Active),
        updated_at = CURRENT_TIMESTAMP;
    """
    
    conn = None 
    try:
        cfg = config['MYSQL']
        logging.info("MySQL'e bağlanılıyor (Senkronizasyon Modu)...")
        conn = mysql.connector.connect(
            host=cfg['host'],
            database=cfg['database'],
            user=cfg['user'],
            password=cfg['password']
        )
        cursor = conn.cursor()
        
        # --- A. HEDEFTEN PASİFE ÇEKME İŞLEMİ (SOFT DELETE) ---
        
        logging.info("MySQL'deki mevcut seri numaraları çekiliyor...")
        # Sadece serial_number alıyoruz karşılaştırma için
        cursor.execute("SELECT serial_number FROM products")
        target_serials = {row[0] for row in cursor.fetchall() if row[0]}
        
        # Kaynakta olmayanları bul
        serials_to_deactivate = target_serials - source_serials
        
        if serials_to_deactivate:
            logging.warning(f"MSSQL kaynağında bulunmayan {len(serials_to_deactivate)} adet ürün PASİFE ÇEKİLECEK...")
            
            soft_delete_query = """
                UPDATE products 
                SET is_Active = 0, updated_at = CURRENT_TIMESTAMP 
                WHERE serial_number = %s
            """
            
            deactivate_data = [(serial,) for serial in serials_to_deactivate] 
            cursor.executemany(soft_delete_query, deactivate_data)
            logging.warning(f"{cursor.rowcount} adet ürün pasif duruma getirildi.")
        else:
            logging.info("Pasife çekilecek ürün bulunamadı.")
            
        # --- B. KAYNAKTAN EKLEME/GÜNCELLEME İŞLEMİ (UPSERT) ---
        
        if data_for_mysql_upsert:
            logging.info(f"{len(data_for_mysql_upsert)} adet ürün MySQL'e eklenecek/güncellenecek...")
            cursor.executemany(upsert_query, data_for_mysql_upsert)
            logging.info(f"MySQL'e {cursor.rowcount} kayıt eklendi/güncellendi.")
        else:
            logging.info("MySQL'e eklenecek/güncellenecek ürün bulunamadı.")
            
        # --- C. İŞLEMİ ONAYLAMA (COMMIT) ---
        
        conn.commit()
        logging.info("Senkronizasyon başarıyla tamamlandı (Commit).")
            
    except Exception as e:
        logging.error(f"MySQL senkronizasyon hatası: {e}")
        if conn:
            conn.rollback() 
            logging.warning("İşlem geri alındı (Rollback).")
    finally:
        if conn and conn.is_connected():
            conn.close()
            logging.info("MySQL bağlantısı kapatıldı.")


def main():
    logging.info("ETL Ürün Senkronizasyon süreci başlatıldı.")
    start_time = datetime.now()
    
    config = read_config()
    if not config:
        return

    # 1. Extract
    mssql_data = extract_products_from_mssql(config)
    
    # 2. Sync
    if mssql_data is not None:
        sync_products_to_mysql(config, mssql_data)
    else:
        logging.error("MSSQL verisi alınamadı.")
        
    end_time = datetime.now()
    logging.info(f"ETL süreci tamamlandı. Toplam süre: {end_time - start_time}")

if __name__ == "__main__":
    main()
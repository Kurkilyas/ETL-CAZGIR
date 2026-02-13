import pyodbc
import mysql.connector
import configparser
import logging
from datetime import datetime
import os

# --- GÜNCELLENMİŞ HATA TAKİBİ AYARLARI (DEPOLAR İÇİN) ---

# Log formatını tanımla
log_formatter = logging.Formatter('%(asctime)s - %(levelname)s - %(message)s')

# 'logs' klasörünün var olduğundan emin ol
log_dir = 'logs'
os.makedirs(log_dir, exist_ok=True)

# Log dosyasının tam yolu
log_file_path = os.path.join(log_dir, 'warehouses.log') 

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

def extract_warehouses_from_mssql(config):
    """
    Kaynak MSSQL veritabanından depo verilerini çeker.
    """
    
    sql_query = """
    SELECT 
        [IND]
        ,[DEPOADI]
        ,[DEPOKODU]
        ,[ACIKLAMA]
        ,[STATUS]
    FROM [VEGADB].[dbo].[F0102TBLDEPOLAR]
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
            logging.info("MSSQL'den depo verileri çekiliyor (Extract)...")
            cursor.execute(sql_query)
            rows = cursor.fetchall() 
            logging.info(f"MSSQL'den {len(rows)} adet depo kaydı çekildi.")
            return rows
            
    except Exception as e:
        logging.error(f"MSSQL veri çekme hatası: {e}")
        return None

def sync_warehouses_to_mysql(config, mssql_rows):
    """
    Çekilen depo verisini MySQL 'warehouses' tablosuna senkronize eder.
    1. Kaynaktaki (MSSQL) verileri ekler/günceller (UPSERT).
    2. Kaynakta olmayan verileri PASİFE ÇEKER (Soft Delete).
       (Hata 1451'i önlemek için DELETE yerine UPDATE is_active=0 kullanılır)
    """

    # --- 1. Transform Adımı ---
    data_for_mysql_upsert = []
    source_codes = set() 

    if mssql_rows is None:
        mssql_rows = [] 
    
    for row in mssql_rows:
        # TRANSFORM: STATUS -> is_active
        is_active_flag = 0 if row.STATUS == 2 else 1
        
        clean_code = row.DEPOKODU.strip() if row.DEPOKODU else None
        clean_name = row.DEPOADI.strip() if row.DEPOADI else None
        clean_desc = row.ACIKLAMA.strip() if row.ACIKLAMA else None

        if not clean_code:
            logging.warning(f"Boş DEPOKODU bulundu (IND: {row.IND}). Atlanıyor.")
            continue

        data_for_mysql_upsert.append((
            row.IND,          # 1. %s (IND)
            clean_code,       # 2. %s (warehouse_code)
            clean_name,       # 3. %s (warehouse_name)
            clean_desc,       # 4. %s (description)
            is_active_flag    # 5. %s (is_active)
        ))
        
        source_codes.add(clean_code) 

    logging.info(f"MSSQL'den {len(source_codes)} adet benzersiz depo kodu hazırlandı.")

    # --- 2. Load & Soft Delete Adımı ---
    
    upsert_query = """
    INSERT INTO warehouses 
    (
        IND,
        warehouse_code,             
        warehouse_name,             
        description,                
        is_active,                  
        created_at,                 
        updated_at                  
    )
    VALUES (%s, %s, %s, %s, %s, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
    ON DUPLICATE KEY UPDATE
        IND = VALUES(IND),
        warehouse_code = VALUES(warehouse_code),
        warehouse_name = VALUES(warehouse_name),
        description = VALUES(description),
        is_active = VALUES(is_active),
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
        # DELETE yapmak yerine is_active = 0 yapacağız.
        
        logging.info("MySQL'deki mevcut depo kodları çekiliyor...")
        cursor.execute("SELECT warehouse_code FROM warehouses")
        target_codes = {row[0] for row in cursor.fetchall() if row[0]}
        
        # Kaynakta olmayanları bul
        codes_to_deactivate = target_codes - source_codes
        
        if codes_to_deactivate:
            logging.warning(f"MSSQL kaynağında bulunmayan {len(codes_to_deactivate)} adet kayıt PASİFE ÇEKİLECEK (Soft Delete)...")
            
            # --- ÖNEMLİ DEĞİŞİKLİK BURADA ---
            # DELETE yerine UPDATE kullanıyoruz.
            soft_delete_query = """
                UPDATE warehouses 
                SET is_active = 0, updated_at = CURRENT_TIMESTAMP 
                WHERE warehouse_code = %s
            """
            
            deactivate_data = [(code,) for code in codes_to_deactivate] 
            cursor.executemany(soft_delete_query, deactivate_data)
            logging.warning(f"{cursor.rowcount} adet depo pasif duruma getirildi (Silinmedi).")
        else:
            logging.info("Pasife çekilecek kayıt bulunamadı.")
            
        # --- B. KAYNAKTAN EKLEME/GÜNCELLEME İŞLEMİ (UPSERT) ---
        
        if data_for_mysql_upsert:
            logging.info(f"{len(data_for_mysql_upsert)} adet kayıt MySQL'e eklenecek/güncellenecek...")
            cursor.executemany(upsert_query, data_for_mysql_upsert)
            logging.info(f"MySQL'e {cursor.rowcount} kayıt eklendi/güncellendi.")
        else:
            logging.info("MySQL'e eklenecek/güncellenecek kayıt bulunamadı.")
            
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
    logging.info("ETL Depo Senkronizasyon süreci başlatıldı.")
    start_time = datetime.now()
    
    config = read_config()
    if not config:
        return

    # 1. Extract
    mssql_data = extract_warehouses_from_mssql(config)
    
    # 2. Sync
    if mssql_data is not None:
        sync_warehouses_to_mysql(config, mssql_data)
    else:
        logging.error("MSSQL verisi alınamadı.")
        
    end_time = datetime.now()
    logging.info(f"ETL süreci tamamlandı. Toplam süre: {end_time - start_time}")

if __name__ == "__main__":
    main()
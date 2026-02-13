import pyodbc
import mysql.connector
import configparser
import logging
import os
from datetime import datetime

# Logs klasörünü oluştur (yoksa)
log_dir = 'logs'
if not os.path.exists(log_dir):
    os.makedirs(log_dir)

# Log dosyası adı (tarih-saat ile)
log_filename = os.path.join(log_dir, f'sync_material_groups_{datetime.now().strftime("%Y%m%d")}.log')

# Hata takibi için loglama ayarları
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler(log_filename, encoding='utf-8')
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
    Kaynak MSSQL veritabanından KOD2 verilerini çeker.
    """
    
    sql_query = """
    SELECT 
        KOD2
    FROM [F0102TBLSTOKLAR]
    WHERE KOD2 IS NOT NULL AND KOD2 <> ''
    GROUP BY KOD2;
    """
    
    try:
        cfg = config['MSSQL']
        
        # Bağlantı dizesi oluşturma
        if cfg.getboolean('trusted_connection', False):
            conn_str = f"DRIVER={cfg['driver']};SERVER={cfg['server']};DATABASE={cfg['database']};TRUSTED_CONNECTION=yes;"
        else:
            conn_str = f"DRIVER={cfg['driver']};SERVER={cfg['server']};DATABASE={cfg['database']};UID={cfg['username']};PWD={cfg['password']};"
            
        logging.info("MSSQL'e bağlanılıyor...")
        with pyodbc.connect(conn_str) as conn:
            cursor = conn.cursor()
            logging.info("MSSQL'den material group verileri çekiliyor (Extract)...")
            cursor.execute(sql_query)
            rows = cursor.fetchall() 
            logging.info(f"MSSQL'den {len(rows)} adet KOD2 grubu çekildi.")
            return rows
            
    except Exception as e:
        logging.error(f"MSSQL veri çekme hatası: {e}")
        return None

def load_to_mysql_and_upsert(config, data):
    """
    Çekilen KOD2 verilerini MySQL'e "UPSERT" mantığıyla yükler.
    Sadece INSERT ve UPDATE yapar, DELETE yapmaz.
    Mevcut kayıtları kontrol eder, sadece yeni olanları ekler.
    """
    if not data:
        logging.warning("MySQL'e yüklenecek veri bulunamadı.")
        return

    # INSERT IGNORE sorgusu - duplicate kayıtları görmezden gelir
    insert_query = """
    INSERT IGNORE INTO materialgroup (name, is_active)
    VALUES (%s, 1);
    """
    
    try:
        cfg = config['MYSQL']
        logging.info("MySQL'e bağlanılıyor...")
        with mysql.connector.connect(
            host=cfg['host'],
            database=cfg['database'],
            user=cfg['user'],
            password=cfg['password']
        ) as conn:
            cursor = conn.cursor()
            
            # Önce mevcut kayıtları çek
            logging.info("MySQL'den mevcut material group kayıtları kontrol ediliyor...")
            cursor.execute("SELECT name FROM materialgroup")
            existing_names = {row[0].strip() for row in cursor.fetchall()}
            logging.info(f"MySQL'de {len(existing_names)} adet mevcut material group bulundu.")
            
            # Veriyi hazırlama - sadece yeni olanları ekle
            data_for_mysql = []
            skipped_count = 0
            
            for row in data:
                # KOD2 değerini al (varsa boşluklarını temizle)
                kod2_value = row.KOD2.strip() if row.KOD2 else None
                
                if kod2_value:
                    # Eğer daha önce eklenmemişse listeye ekle
                    if kod2_value not in existing_names:
                        data_for_mysql.append((kod2_value,))
                    else:
                        skipped_count += 1
            
            if skipped_count > 0:
                logging.info(f"{skipped_count} adet kayıt zaten mevcut, atlanıyor.")
            
            if not data_for_mysql:
                logging.info("MySQL'e yüklenecek yeni material group verisi bulunamadı. Tüm kayıtlar zaten mevcut.")
                return
            
            # MySQL'e yeni verileri yükleme
            logging.info(f"MySQL'e {len(data_for_mysql)} adet yeni material group verisi yükleniyor...")
            
            cursor.executemany(insert_query, data_for_mysql)
            conn.commit()
            logging.info(f"MySQL'e {cursor.rowcount} adet yeni material group kaydı eklendi.")
            
    except Exception as e:
        logging.error(f"MySQL veri yükleme hatası: {e}")
        if 'conn' in locals() and conn.is_connected():
            conn.rollback()

def main():
    logging.info("Material Groups ETL süreci başlatıldı.")
    start_time = datetime.now()
    
    config = read_config()
    if not config:
        return

    # 1. Extract (Veri Çekme)
    mssql_data = extract_from_mssql(config)
    
    # 2. Load (Yükleme)
    if mssql_data is not None:
        load_to_mysql_and_upsert(config, mssql_data)
    
    end_time = datetime.now()
    logging.info(f"Material Groups ETL süreci tamamlandı. Toplam süre: {end_time - start_time}")

if __name__ == "__main__":
    main()


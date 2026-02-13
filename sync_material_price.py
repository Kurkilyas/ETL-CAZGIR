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
log_filename = os.path.join(log_dir, 'materialprices.log')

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
    Kaynak MSSQL veritabanından stok fiyatı verilerini çeker.
    (Kullanıcının sağladığı sorgu birebir kullanıldı)
    """
    
    # --- KULLANICININ İSTEDİĞİ SQL SORGUSU ---
    sql_query = """
    ;WITH STOKLAR AS
    (
        SELECT
            
            STK.STOKKODU,
            STK.IND
            ,STK.ALISFIYATI
            ,STK.ALISFIYATIDEGISMETARIHI
            
        FROM F0102TBLSTOKLAR AS STK WITH (NOLOCK)
        LEFT JOIN F0102TBLBIRIMLEREX AS TBLBIRIMLEREX WITH (NOLOCK) ON STK.BIRIMEX = TBLBIRIMLEREX.IND
        WHERE STK.IND >= 100
            AND STK.STOKTIPI = 18  -- Hammadde idsi
            AND ISNULL(STK.STATUS, 0) <> 2
        GROUP BY STK.STOKKODU
            ,STK.IND
            ,STK.ALISFIYATI
            ,STK.ALISFIYATIDEGISMETARIHI
            
            
    )
    ,ENVANTER AS
    (
        SELECT
            ENV.STOKNO
            ,SUM(ENV.ENVANTER) AS KALAN
        FROM
        (
            SELECT
                ENV.STOKNO
                ,ENV.DEPO
                ,SUM(ENV.ENVANTER) AS ENVANTER
            FROM F0102D0013TBLDEPOENVANTER AS ENV WITH (NOLOCK)
            LEFT JOIN F0102TBLDEPOLAR AS DEPOLAR ON DEPOLAR.IND = ENV.DEPO
            WHERE ENV.STOKNO IN (SELECT IND FROM STOKLAR)
                AND ISNULL(DEPOLAR.STATUS, 0) <> 2
                
            GROUP BY ENV.STOKNO, ENV.DEPO
        ) AS ENV
        GROUP BY ENV.STOKNO
    )

    SELECT
        STK.STOKKODU,
        STK.ALISFIYATI,
        STK.ALISFIYATIDEGISMETARIHI

        
    FROM STOKLAR AS STK
    INNER JOIN ENVANTER AS E ON STK.IND = E.STOKNO where (STK.STOKKODU LIKE 'F0%' OR STK.STOKKODU LIKE 'F1%' OR STK.STOKKODU LIKE 'F2%') ;
    """
    # --- SQL KODU BİTİŞİ ---
    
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
            logging.info("MSSQL'den veriler çekiliyor (Extract)...")
            cursor.execute(sql_query)
            # Dönen kolonlar: STOKKODU, ALISFIYATI, ALISFIYATIDEGISMETARIHI
            rows = cursor.fetchall() 
            logging.info(f"MSSQL'den {len(rows)} adet kayıt çekildi.")
            return rows
            
    except Exception as e:
        logging.error(f"MSSQL veri çekme hatası: {e}")
        return None

def load_prices_to_mysql_upsert(config, data):
    """
    Çekilen veriyi MySQL 'materialprices' tablosuna "UPSERT" mantığıyla yükler.
    """
    if not data:
        logging.warning("MySQL'e yüklenecek veri bulunamadı.")
        return

    # MySQL 'INSERT ... ON DUPLICATE KEY UPDATE' sorgusu
    #
    # YENİ KAYITSA (INSERT):
    #   stock_code, vega_last_purchase_price, vega_last_purchase_date, currency_id, created_at, updated_at
    #   alanlarını doldurur. Diğer alanlar (purchase_unit_price vb.) varsayılan (NULL) kalır.
    #
    # VARSA (UPDATE):
    #   SADECE vega_last_purchase_price, vega_last_purchase_date ve updated_at güncellenir.
    #   'currency_id = 1' eklenerek mevcut kayıtlarda bu değerin eksik olması durumuna
    #   karşı bir güvence sağlanır.
    
    upsert_query = """
    INSERT INTO materialprices 
    (
        stock_code,                 
        vega_last_purchase_price,   
        vega_last_purchase_date,    
        currency_id,                
        created_at,                 
        updated_at                  
    )
    VALUES (%s, %s, %s, 1, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
    ON DUPLICATE KEY UPDATE
        vega_last_purchase_price = VALUES(vega_last_purchase_price),
        vega_last_purchase_date = VALUES(vega_last_purchase_date),
        currency_id = 1,
        updated_at = CURRENT_TIMESTAMP;
    """
    
    # executemany için veriyi hazırlama
    # MSSQL'den gelen 3 kolonu (STOKKODU, ALISFIYATI, ALISFIYATIDEGISMETARIHI)
    # VALUES (%s, %s, %s) kısmına eşleştiriyoruz.
    data_for_mysql = []
    for row in data:
        data_for_mysql.append((
            row.STOKKODU,                   # 1. %s (stock_code)
            row.ALISFIYATI,                 # 2. %s (vega_last_purchase_price)
            row.ALISFIYATIDEGISMETARIHI     # 3. %s (vega_last_purchase_date)
        ))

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
            logging.info("MySQL 'materialprices' tablosuna veri yükleniyor (Load - Upsert)...")
            
            cursor.executemany(upsert_query, data_for_mysql)
            conn.commit()
            logging.info(f"MySQL'e {cursor.rowcount} kayıt eklendi/güncellendi.")
            
    except Exception as e:
        logging.error(f"MySQL veri yükleme hatası: {e}")
        if 'conn' in locals() and conn.is_connected():
            conn.rollback()

def main():
    logging.info("ETL Fiyat Güncelleme süreci başlatıldı.")
    start_time = datetime.now()
    
    config = read_config()
    if not config:
        return

    # 1. Extract (Veri Çekme)
    mssql_data = extract_from_mssql(config)
    
    # 2. Load (Yükleme ve Dönüştürme/UPSERT)
    if mssql_data is not None:
        load_prices_to_mysql_upsert(config, mssql_data)
    
    end_time = datetime.now()
    logging.info(f"ETL süreci tamamlandı. Toplam süre: {end_time - start_time}")

if __name__ == "__main__":
    main()
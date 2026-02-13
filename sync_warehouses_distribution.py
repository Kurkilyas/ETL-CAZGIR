import pyodbc
import mysql.connector
import configparser
import logging
from datetime import datetime
import os
from decimal import Decimal, InvalidOperation

# --- LOGLAMA AYARLARI ---
log_formatter = logging.Formatter('%(asctime)s - %(levelname)s - %(message)s')
log_dir = 'logs'
os.makedirs(log_dir, exist_ok=True)
log_file_path = os.path.join(log_dir, 'warehouse_distribution.log') 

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
# --- LOGLAMA BİTTİ ---


def read_config():
    """config.ini dosyasını okur."""
    try:
        config = configparser.ConfigParser()
        config.read('config.ini')
        return config
    except Exception as e:
        logging.error(f"Config dosyası okunamadı (config.ini): {e}")
        return None

def extract_distribution_from_mssql(config):
    """
    Kaynak MSSQL veritabanından depo bazlı stok dağılım verilerini çeker.
    """
    
    sql_query = """
    ;
    WITH STOKLAR AS
    (
        SELECT
            STK.IND
            ,STK.STOKKODU
            ,STK.MALINCINSI
            ,STK.KOD1
            ,STK.KOD2
            ,STK.KOD3
            ,STK.KOD4
            ,STK.KOD5
            ,STK.KOD6
            ,STK.KOD7
            ,STK.KOD8
            ,STK.KOD9
            ,STK.KOD10
            ,STK.STOKTIPI
            ,TBLBIRIMLEREX.BIRIMADI
        FROM F0102TBLSTOKLAR AS STK WITH (NOLOCK)
        LEFT JOIN F0102TBLBIRIMLEREX AS TBLBIRIMLEREX WITH (NOLOCK) ON STK.BIRIMEX = TBLBIRIMLEREX.IND
        WHERE STK.IND>=100
            AND STK.STOKTIPI =18 --Hammadde idsi
            AND STK.STOKKODU LIKE 'F%'
            AND ISNULL(STK.STATUS,0)<>2
        GROUP BY STK.IND
            ,STK.STOKKODU
            ,STK.MALINCINSI
            ,STK.KOD1
            ,STK.KOD2
            ,STK.KOD3
            ,STK.KOD4
            ,STK.KOD5
            ,STK.KOD6
            ,STK.KOD7
            ,STK.KOD8
            ,STK.KOD9
            ,STK.KOD10
            ,STK.STOKTIPI
            ,TBLBIRIMLEREX.BIRIMADI
    )
    ,ENVANTER AS
    (
        SELECT
            ENV.STOKNO
            ,ENV.DEPO
            ,DEPOLAR.DEPOADI 
            ,SUM(ENV.ENVANTER) AS DEPO_MIKTARI 
        FROM F0102D0013TBLDEPOENVANTER AS ENV WITH (NOLOCK) 
        INNER JOIN F0102TBLDEPOLAR AS DEPOLAR ON DEPOLAR.IND = ENV.DEPO
        WHERE 
            ENV.STOKNO IN (SELECT IND FROM STOKLAR)
            AND ISNULL(DEPOLAR.STATUS, 0) <> 2
        GROUP BY 
            ENV.STOKNO, 
            ENV.DEPO,   
            DEPOLAR.DEPOADI 
    )
    SELECT
        STK.STOKKODU
        ,E.DEPO_MIKTARI 
        ,E.DEPO AS DEPO_IND
    FROM 
        STOKLAR AS STK
    INNER JOIN 
        ENVANTER AS E ON STK.IND = E.STOKNO 
        where (STK.STOKKODU LIKE 'F0%' OR STK.STOKKODU LIKE 'F1%' OR STK.STOKKODU LIKE 'F2%')
    ORDER BY 
        STK.STOKKODU, E.DEPOADI;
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
            logging.info("MSSQL'den depo dağılım verisi çekiliyor (Extract)...")
            cursor.execute(sql_query)
            rows = cursor.fetchall() 
            logging.info(f"MSSQL'den {len(rows)} adet depo dağılım kaydı çekildi.")
            return rows
            
    except Exception as e:
        logging.error(f"MSSQL veri çekme hatası: {e}")
        return None

def load_distribution_to_mysql_sync(config, data):
    """
    Bu fonksiyon hem UPSERT yapar hem de kaynakta olmayanları SİLER (DELETE).
    """
    if data is None:
        data = []

    # --- ADIM 1: MySQL'deki MEVCUT tüm kayıtları öğren ---
    existing_records = set()
    
    try:
        cfg = config['MYSQL']
        conn_check = mysql.connector.connect(
            host=cfg['host'], database=cfg['database'], user=cfg['user'], password=cfg['password']
        )
        cursor_check = conn_check.cursor()
        
        # Önceden sadece >0 olanları alıyorduk, şimdi hepsini alalım ki temizlik tam olsun.
        cursor_check.execute("SELECT stock_code, depo_ind FROM wareHouseDistribution")
        
        for row in cursor_check.fetchall():
            # (StokKodu, DepoID) ikilisini kümeye ekle
            existing_records.add((row[0], row[1]))
        
        conn_check.close()
        logging.info(f"MySQL'de şu an toplam {len(existing_records)} adet kayıt var.")

    except Exception as e:
        logging.error(f"MySQL mevcut durum okuma hatası: {e}")
        return

    # --- ADIM 2: Gelen veriyi hazırla ve gelenleri not et ---
    
    upsert_query = """
    INSERT INTO wareHouseDistribution 
    (stock_code, depo_ind, stock_quantity, created_at, updated_at)
    VALUES (%s, %s, %s, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
    ON DUPLICATE KEY UPDATE
        stock_quantity = VALUES(stock_quantity),
        updated_at = CURRENT_TIMESTAMP;
    """
    
    data_for_mysql = []
    incoming_keys = set() # MSSQL'den gelenler burada toplanacak
    quant_error_count = 0
    
    for row in data:
        try:
            clean_stock_code = row.STOKKODU.strip() if row.STOKKODU else None
            
            quantity = Decimal('0.00')
            if row.DEPO_MIKTARI is not None:
                quantity = Decimal(str(row.DEPO_MIKTARI))
            quantity_rounded = round(quantity, 2)
            
            # MySQL için liste hazırla
            data_for_mysql.append((
                clean_stock_code,       
                row.DEPO_IND,           
                quantity_rounded        
            ))
            
            # Gelen anahtarları not et
            if clean_stock_code and row.DEPO_IND is not None:
                incoming_keys.add((clean_stock_code, row.DEPO_IND))
                
        except (InvalidOperation, TypeError) as e:
            quant_error_count += 1
            logging.warning(f"Geçersiz miktar formatı: {row.STOKKODU}. Atlandı.")

    # --- ADIM 3: Veritabanına Yazma (Transaction Başlangıcı) ---
    conn = None
    try:
        cfg = config['MYSQL']
        logging.info("MySQL'e bağlanılıyor (Yazma Modu)...")
        conn = mysql.connector.connect(
            host=cfg['host'], database=cfg['database'], user=cfg['user'], password=cfg['password']
        )
        cursor = conn.cursor()
        
        # A. Gelenleri Güncelle (UPSERT)
        if data_for_mysql:
            logging.info(f"MySQL'e {len(data_for_mysql)} güncel kayıt işleniyor...")
            cursor.executemany(upsert_query, data_for_mysql)
            logging.info(f"UPSERT tamamlandı. Etkilenen satır: {cursor.rowcount}")

        # B. Kayıp Olanları SİL (DELETE Logic)
        # Matematik: (MySQL'de Olanlar) - (MSSQL'den Gelenler) = (Silinecekler)
        to_delete = existing_records - incoming_keys
        
        if to_delete:
            logging.warning(f"Dikkat: {len(to_delete)} adet kaydın kaynakta (MSSQL) artık olmadığı tespit edildi. MySQL'den SİLİNİYOR.")
            
            # --- GÜNCELLENEN KISIM: UPDATE yerine DELETE ---
            delete_query = """
                DELETE FROM wareHouseDistribution 
                WHERE stock_code = %s AND depo_ind = %s
            """
            
            # Set verisini listeye çevirip executemany'e veriyoruz
            delete_data = list(to_delete)
            cursor.executemany(delete_query, delete_data)
            logging.warning(f"{cursor.rowcount} adet kayıt MySQL'den silindi.")
        else:
            logging.info("Silinecek (kaynakta kaybolan) kayıt bulunamadı.")

        conn.commit()
        logging.info("Tüm işlemler başarıyla kaydedildi.")

    except Exception as e:
        logging.error(f"MySQL yazma hatası: {e}")
        if conn and conn.is_connected():
            conn.rollback()
    finally:
        if conn and conn.is_connected():
            conn.close()

def main():
    logging.info("ETL Depo Dağılım Aktarım (Sync - Delete) süreci başlatıldı.")
    start_time = datetime.now()
    
    config = read_config()
    if not config:
        return

    # 1. Extract
    mssql_data = extract_distribution_from_mssql(config)
    
    # 2. Load & Sync
    if mssql_data is not None:
        load_distribution_to_mysql_sync(config, mssql_data)
    
    end_time = datetime.now()
    logging.info(f"ETL süreci tamamlandı. Toplam süre: {end_time - start_time}")

if __name__ == "__main__":
    main()
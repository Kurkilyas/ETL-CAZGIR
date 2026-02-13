import pyodbc
import mysql.connector
import configparser
import logging
import os
from datetime import datetime

# --- LOGLAMA KURULUMU ---
log_dir = 'logs'
os.makedirs(log_dir, exist_ok=True)
log_file_path = os.path.join(log_dir, 'mismatch_check.log') 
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

def get_mysql_material_codes(config):
    """
    Hedef MySQL 'materials' tablosundaki
    tüm 'stock_code' listesini çeker.
    """
    conn = None
    try:
        cfg = config['MYSQL']
        logging.info("MySQL'e bağlanılıyor ('materials' tablosu için)...")
        conn = mysql.connector.connect(
            host=cfg['host'],
            database=cfg['database'],
            user=cfg['user'],
            password=cfg['password']
        )
        cursor = conn.cursor()
        cursor.execute("SELECT DISTINCT stock_code FROM materials")
        rows = cursor.fetchall()
        # Hızlı arama için bir 'set' (küme) oluşturalım
        codes_set = {row[0].strip() for row in rows if row[0]}
        logging.info(f"MySQL 'materials' tablosunda {len(codes_set)} adet benzersiz STOKKODU bulundu.")
        return codes_set
            
    except Exception as e:
        logging.error(f"MySQL ('materials') veri çekme hatası: {e}")
        return None
    finally:
        if conn and conn.is_connected():
            conn.close()


def get_mssql_order_codes(config):
    """
    Kaynak MSSQL'den 'purchaseorders' script'inin 
    çektiği tüm stok kodlarını alır.
    """
    
    # Bu sorgu, Hata 1452'yi tetikleyen 'purchaseorders' script'indeki sorgudur.
    sql_query = """
    SELECT
        DISTINCT TBLSTOKLAR.STOKKODU
    FROM F0102D0012TBLVERSIPLIST AS TBLSIPLIST
    LEFT JOIN F0102D0012TBLVERSIPHAREKET AS TBLSIPHAREKET ON TBLSIPHAREKET.IND = TBLSIPLIST.SATIRNO
    LEFT JOIN F0102D0012TBLVERSIPBASLIK AS TBLSIPBASLIK ON TBLSIPBASLIK.IND=TBLSIPHAREKET.EVRAKNO
    LEFT JOIN F0102TBLSTOKLAR AS TBLSTOKLAR ON TBLSTOKLAR.IND=TBLSIPHAREKET.STOKNO
    
    WHERE
        TBLSIPHAREKET.STOKTIPI NOT IN ( 7,9,25) 
        AND TBLSIPBASLIK.AK=0 
        AND TBLSIPBASLIK.TARIH >= '2025-01-01' 
        AND TBLSIPBASLIK.IPTAL = 0
        
        -- Materials Filtreleri (Python script'inde olduğu gibi)
        AND TBLSTOKLAR.STOKTIPI IN (3,18)
        AND ISNULL(TBLSTOKLAR.STATUS, 0) <> 2
        AND LEN(TBLSTOKLAR.STOKKODU) <= 50
        AND NOT TBLSTOKLAR.STOKKODU LIKE 'M%'
        
    -- HAVING KISMI BURADA GEREKLİ DEĞİL, SADECE STOK KODLARINI KONTROL EDİYORUZ
    """
    
    conn = None
    try:
        cfg = config['MSSQL']
        if cfg.getboolean('trusted_connection', False):
            conn_str = f"DRIVER={cfg['driver']};SERVER={cfg['server']};DATABASE={cfg['database']};TRUSTED_CONNECTION=yes;"
        else:
            conn_str = f"DRIVER={cfg['driver']};SERVER={cfg['server']};DATABASE={cfg['database']};UID={cfg['username']};PWD={cfg['password']};"
            
        logging.info("MSSQL'e bağlanılıyor (Sipariş stok kodları için)...")
        conn = pyodbc.connect(conn_str)
        cursor = conn.cursor()
        cursor.execute(sql_query)
        rows = cursor.fetchall()
        # Hızlı arama için Python'da bir 'set' (küme) oluşturalım
        codes_set = {row.STOKKODU.strip() for row in rows if row.STOKKODU}
        logging.info(f"MSSQL Sipariş sorgusundan {len(codes_set)} adet STOKKODU bulundu.")
        return codes_set
            
    except Exception as e:
        logging.error(f"MSSQL (Sipariş) veri çekme hatası: {e}")
        return None
    finally:
        if conn:
            conn.close()


def main():
    logging.info("Kayıp Stok Kodu Denetim Script'i başlatıldı.")
    start_time = datetime.now()
    
    config = read_config()
    if not config:
        return

    # 1. Adım: MySQL'den 'materials' tablosundaki ana malzeme kodlarını al
    mysql_material_codes = get_mysql_material_codes(config)
    
    # 2. Adım: MSSQL'den hata veren 'siparişler' sorgusundaki kodları al
    mssql_order_codes = get_mssql_order_codes(config)
    
    if mssql_order_codes is None or mysql_material_codes is None:
        logging.error("Veri setlerinden biri çekilemedi. İşlem durduruldu.")
        return

    # 3. Adım: Karşılaştırma (Set Operasyonu)
    # MSSQL sipariş listesinde olup, MySQL ana malzeme listesinde OLMAYAN kodları bul
    missing_in_mysql = mssql_order_codes - mysql_material_codes

    if not missing_in_mysql:
        logging.info("--- MÜKEMMEL ---")
        logging.info("Tüm sipariş stok kodları 'materials' tablosunda mevcut görünüyor. Hata 1452 almamalısınız.")
        logging.info("Eğer hala hata alıyorsanız, lütfen 'materials' ETL script'ini tekrar çalıştırın.")
    else:
        logging.warning("--- HATA 1452 NEDENİ BULUNDU ---")
        logging.warning(f"Toplam {len(missing_in_mysql)} adet stok kodu, 'purchaseorders' script'inde var ANCAK 'materials' tablosunda EKSİK:")
        for code in sorted(list(missing_in_mysql)):
            logging.warning(f"  -> {code}")
        logging.warning("Bu kodlar, 'materials' ETL script'inin 'ENVANTER' tablosuyla yaptığı 'INNER JOIN' nedeniyle elenmiş olabilir.")
        logging.warning("Çözüm: 'materials' ETL script'ini, envanteri olmayan stokları da alacak şekilde (LEFT JOIN) güncelleyin VEYA bu stokları 'purchaseorders' script'inden (bu denetim script'indeki sorguya 'WHERE' ekleyerek) hariç tutun.")

    end_time = datetime.now()
    logging.info(f"Denetim tamamlandı. Toplam süre: {end_time - start_time}")

if __name__ == "__main__":
    main()
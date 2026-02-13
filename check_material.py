import pyodbc
import mysql.connector
import configparser
import logging

# Hata takibi için loglama ayarları
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')

def read_config():
    """config.ini dosyasını okur."""
    try:
        config = configparser.ConfigParser()
        config.read('config.ini')
        return config
    except Exception as e:
        logging.error(f"Config dosyası okunamadı (config.ini): {e}")
        return None

def get_mssql_price_codes(config):
    """
    HATA VEREN (materialprices) MSSQL sorgusundan
    tüm 'STOKKODU' listesini çeker.
    """
    
    # Hata veren script'inizdeki sorgunun aynısı,
    # SADECE en sondaki SELECT'te STOKKODU'nu alıyoruz.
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
            AND STK.STOKTIPI IN (3,18) -- Hammadde idsi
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
            FROM F0102D0012TBLDEPOENVANTER AS ENV WITH (NOLOCK)
            LEFT JOIN F0102TBLDEPOLAR AS DEPOLAR ON DEPOLAR.IND = ENV.DEPO
            WHERE ENV.STOKNO IN (SELECT IND FROM STOKLAR)
                AND ISNULL(DEPOLAR.STATUS, 0) <> 2
            GROUP BY ENV.STOKNO, ENV.DEPO
        ) AS ENV
        GROUP BY ENV.STOKNO
    )
    SELECT
        STK.STOKKODU
    FROM STOKLAR AS STK
    INNER JOIN ENVANTER AS E ON STK.IND = E.STOKNO;
    """
    
    try:
        cfg = config['MSSQL']
        if cfg.getboolean('trusted_connection', False):
            conn_str = f"DRIVER={cfg['driver']};SERVER={cfg['server']};DATABASE={cfg['database']};TRUSTED_CONNECTION=yes;"
        else:
            conn_str = f"DRIVER={cfg['driver']};SERVER={cfg['server']};DATABASE={cfg['database']};UID={cfg['username']};PWD={cfg['password']};"
            
        logging.info("MSSQL'e bağlanılıyor (Fiyat kodları için)...")
        with pyodbc.connect(conn_str) as conn:
            cursor = conn.cursor()
            cursor.execute(sql_query)
            rows = cursor.fetchall()
            # Hızlı arama için Python'da bir 'set' (küme) oluşturalım
            codes_set = {row.STOKKODU.strip() for row in rows if row.STOKKODU}
            logging.info(f"MSSQL Fiyat sorgusundan {len(codes_set)} adet STOKKODU bulundu.")
            return codes_set
            
    except Exception as e:
        logging.error(f"MSSQL (Fiyat) veri çekme hatası: {e}")
        return None

def get_mysql_material_codes(config):
    """
    Hedef MySQL 'materials' tablosundaki
    tüm 'stock_code' listesini çeker.
    """
    try:
        cfg = config['MYSQL']
        logging.info("MySQL'e bağlanılıyor ('materials' ana tablosu için)...")
        with mysql.connector.connect(
            host=cfg['host'],
            database=cfg['database'],
            user=cfg['user'],
            password=cfg['password']
        ) as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT stock_code FROM materials")
            rows = cursor.fetchall()
            # Hızlı arama için bir 'set' (küme) oluşturalım
            codes_set = {row[0].strip() for row in rows if row[0]}
            logging.info(f"MySQL 'materials' tablosunda {len(codes_set)} adet STOKKODU bulundu.")
            return codes_set
            
    except Exception as e:
        logging.error(f"MySQL ('materials') veri çekme hatası: {e}")
        return None

def main():
    logging.info("Kayıp Stok Kodu Denetim Script'i başlatıldı.")
    
    config = read_config()
    if not config:
        return

    # 1. Adım: MSSQL'den hata veren 'fiyatlar' sorgusundaki kodları al
    # (1482 adet gelmesi beklenen liste)
    mssql_price_codes = get_mssql_price_codes(config)
    
    # 2. Adım: MySQL'den 'materials' tablosundaki ana malzeme kodlarını al
    mysql_material_codes = get_mysql_material_codes(config)
    
    if mssql_price_codes is None or mysql_material_codes is None:
        logging.error("Veri setlerinden biri çekilemedi. İşlem durduruldu.")
        return

    # 3. Adım: Karşılaştırma (Set Operasyonu)
    # MSSQL fiyat listesinde olup, MySQL ana malzeme listesinde OLMAYAN kodları bul
    missing_in_mysql = mssql_price_codes - mysql_material_codes

    if not missing_in_mysql:
        logging.info("--- MÜKEMMEL ---")
        logging.info("Tüm stok kodları 'materials' tablosunda mevcut görünüyor. Eşleşme sorunu yok.")
    else:
        logging.warning("--- BULUNDU: EŞLEŞMEYEN KODLAR ---")
        logging.warning(f"Toplam {len(missing_in_mysql)} adet stok kodu, 'materials' tablosunda EKSİK:")
        for code in sorted(list(missing_in_mysql)):
            print(f"  -> {code}")
        logging.warning("Lütfen bu kodların 'materials' tablosunu dolduran ilk ETL script'i tarafından neden eklenmediğini kontrol edin.")

if __name__ == "__main__":
    main()
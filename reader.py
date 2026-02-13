import json
import os
from reportlab.lib.pagesizes import A4
from reportlab.lib import colors
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont

# --- AYARLAR ---
JSON_DOSYA_ADI = "yedek_03.01.2026.json"  # Senin dosya adın
CIKTI_PDF_ADI = "Benim_Kelime_Listem.pdf"

def pdf_olustur():
    # 1. JSON Dosyasını Oku
    try:
        with open(JSON_DOSYA_ADI, 'r', encoding='utf-8') as f:
            data = json.load(f)
            entries = data.get("entries", [])
    except FileNotFoundError:
        print(f"HATA: '{JSON_DOSYA_ADI}' dosyası bulunamadı. Lütfen dosya adını kontrol et.")
        return

    # Kelimeleri Alfabetik Sıraya Diz (A'dan Z'ye)
    entries.sort(key=lambda x: x.get("word", "").lower())

    print(f"Toplam {len(entries)} kelime bulundu. PDF oluşturuluyor...")

    # 2. PDF Dokümanını Hazırla
    doc = SimpleDocTemplate(
        CIKTI_PDF_ADI,
        pagesize=A4,
        rightMargin=30, leftMargin=30,
        topMargin=30, bottomMargin=30
    )

    # 3. Türkçe Karakter Desteği İçin Font Ayarı
    # Windows'ta genelde Arial bulunur. Linux/Mac kullanıyorsan uygun bir .ttf yolu vermen gerekebilir.
    # Eğer hata alırsan 'arial.ttf' yerine sisteminde olan bir font yolunu yazabilirsin.
    try:
        pdfmetrics.registerFont(TTFont('Arial', 'arial.ttf'))
        font_name = 'Arial'
    except:
        # Eğer Arial yoksa varsayılan fontu kullan (Türkçe karakterler bozuk çıkabilir)
        print("UYARI: Arial fontu bulunamadı, varsayılan font kullanılıyor. Türkçe karakter sorunu olabilir.")
        font_name = 'Helvetica'

    # Stiller
    styles = getSampleStyleSheet()
    
    # Başlık Stili
    title_style = ParagraphStyle(
        'Baslik',
        parent=styles['Heading1'],
        fontName=font_name,
        fontSize=18,
        alignment=1, # 0=Sol, 1=Orta, 2=Sağ
        spaceAfter=20
    )

    # Tablo Hücre Stili (Metin kaydırma için Paragraph kullanacağız)
    cell_style = ParagraphStyle(
        'Hucre',
        parent=styles['Normal'],
        fontName=font_name,
        fontSize=10,
        leading=12
    )
    
    # Başlık Hücre Stili
    header_style = ParagraphStyle(
        'TabloBaslik',
        parent=styles['Normal'],
        fontName=font_name,
        fontSize=11,
        textColor=colors.whitesmoke,
        alignment=1
    )

    # 4. İçerik Oluşturma
    elements = []
    
    # PDF Başlığı
    elements.append(Paragraph("İngilizce Kelime Çalışma Listem", title_style))
    elements.append(Spacer(1, 10))

    # Tablo Verisi Hazırlığı (Başlıklar)
    table_data = [
        [Paragraph("Kelime", header_style), 
         Paragraph("Anlam", header_style), 
         Paragraph("Örnek Cümle", header_style)]
    ]

    # JSON'dan verileri çekip tabloya ekle
    for item in entries:
        word = item.get("word", "")
        meaning = item.get("meaning", "")
        example = item.get("example", "")
        
        # Boş örnekleri doldur
        if not example:
            example = "-"

        # Satır verisi
        row = [
            Paragraph(f"<b>{word}</b>", cell_style), # Kelimeyi kalın yap
            Paragraph(meaning, cell_style),
            Paragraph(f"<i>{example}</i>", cell_style) # Örneği italik yap
        ]
        table_data.append(row)

    # 5. Tabloyu Oluştur ve Şekillendir
    # Sütun Genişlikleri: Toplam A4 genişliği ~530 point kullanılabilir
    col_widths = [100, 150, 280] 
    
    t = Table(table_data, colWidths=col_widths, repeatRows=1)

    t.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.darkblue), # Başlık arka planı
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.whitesmoke), # Başlık yazı rengi
        ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'), # Yazıları yukarı hizala
        ('GRID', (0, 0), (-1, -1), 0.5, colors.lightgrey), # Çizgiler
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.whitesmoke, colors.white]), # Satırları bir gri bir beyaz yap
        ('PADDING', (0, 0), (-1, -1), 6), # Hücre içi boşluk
    ]))

    elements.append(t)

    # 6. PDF'i Kaydet
    try:
        doc.build(elements)
        print(f"BAŞARILI! '{CIKTI_PDF_ADI}' dosyası oluşturuldu.")
    except Exception as e:
        print(f"Bir hata oluştu: {e}")

if __name__ == "__main__":
    pdf_olustur()
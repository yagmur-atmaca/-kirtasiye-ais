# Akademi AIS — Web Sunum Sürümü (Streamlit)

**Ankara Üniversitesi Siyasal Bilgiler Fakültesi · İşletme Bölümü**  
**Ders:** ISL3027 — Accounting Information Systems · **İş Paketi:** WP1  
**Öğrenci:** Muhammed Burhan Kaplan (`22080264`) · **Örnek İşletme:** Akademi Kırtasiye Ltd. Şti.

> **Önemli Not:** Bu web uygulaması eğitim ve canlı sunum amaçlıdır. Her ziyaretçi kendi bağımsız geçici SQLite oturumuyla çalışır; yapılan işlemler diğer ziyaretçileri etkilemez ve kalıcı iş verisi olarak saklanmaz. Bu sürüm, zorunlu akademik Excel prototipinin (`v1.0.2`) veya bağımsız Windows masaüstü uygulamasının (`v2.0.0`) yerine geçmez.

## Özellikler (18 Çalışan Modül)
1. Dashboard · 2. Hesap Planı · 3. Ürün ve Stok Yönetimi · 4. Müşteriler ve Tedarikçiler · 5. Alış İşlemleri · 6. Satış İşlemleri · 7. İade İşlemleri · 8. Tahsilat ve Ödeme · 9. Muhasebe Fişleri · 10. Yevmiye Defteri · 11. Büyük Defter · 12. Mizan · 13. Bilanço · 14. Gelir Tablosu · 15. Özkaynak Değişim Tablosu · 16. KDV Raporu · 17. İç Kontrol Mekanizmaları · 18. PDF ve Excel Rapor İndirme.

## Yerel Çalıştırma
```bash
pip install -r requirements.txt
streamlit run app.py
```

## Streamlit Community Cloud Yayınlama
1. Bu klasörü yeni bir GitHub deposuna (`akademi-ais-web`) yükleyin.
2. [share.streamlit.io](https://share.streamlit.io) adresinde **New app** seçin.
3. Repository: `<kullanici-adiniz>/akademi-ais-web`, Branch: `main`, Main file path: `app.py` seçip **Deploy** düğmesine tıklayın.

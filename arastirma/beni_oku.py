"""Her çıktı klasörüne konan "BENİ OKU.txt": klasördeki dosyaların ne olduğu ve nasıl kullanılacağı.

Not Defteri ile açılacağı için Windows satır sonuyla (CRLF) yazılır.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

AD = "BENİ OKU.txt"


def _yaz(klasor: Path, metin: str) -> None:
    (klasor / AD).write_text(metin.strip() + "\n", encoding="utf-8", newline="\r\n")


def arastirma(klasor: Path, ar, ad: str, simdi: datetime, ist, bolum: int, maskeli: bool) -> None:
    parca = (f"""
  parcalar\\{ad}_bolum01.md … bolum{bolum:02d}.md
      Aynı içeriğin {bolum} bölüme ayrılmış hâli. Yapay zekâ aracı tek dosyayı kabul
      etmezse bölümleri sırayla verin; her bölüm konuları yarıda kesmez.
""" if bolum > 1 else "")
    _yaz(klasor, f"""
ARAŞTIRMA: {ar.ad}
Çalıştırma: {simdi:%d.%m.%Y %H:%M}
Kelimeler: {", ".join(ar.sorgular)}
Kaynaklar: {ar.ozet()}
Toplanan: {ist.konu} konu, {ist.yorum} yorum (tekrar, silinmiş ve bot mesajları ayıklandıktan sonra)

BU KLASÖRDEKİ DOSYALAR

  {ad}.md
      Yapay zekâ aracına (ChatGPT, Claude, Gemini…) verilecek dosya. Tüm konular ve
      yorumlar düz metin olarak tek dosyada; kimin kime cevap verdiği girintiyle görünür.
{parca}
  {ad}.docx
      Aynı içerik Word belgesi olarak: başta içindekiler, kelimeler kalın yazılmış.

  rapor.html
      Tarayıcıda açılan görsel özet: kaynaklara göre dağılım, en çok konuşulan
      konular, aranabilir konu listesi. İnternet gerektirmez.

KULLANICI ADLARI
  {"Kullanıcı adları gizlendi: her kişi 'Kullanıcı 1, 2…' olarak geçer (aynı kişi hep aynı numara)." if maskeli
   else "Kullanıcı adları gerçek hâliyle yazıldı (panelde Ayarlar → “Kullanıcı adlarını gizle” kapalı)."}

NOT
  Her çalıştırma tarih-saatli yeni bir klasöre yazılır; eski sonuçlar silinmez.
  Bu klasörü silmek ya da taşımak programı etkilemez.
""")


def takip(klasor: Path, tk, durum_dosyasi: Path) -> None:
    """Takip klasörüne bir kez yazılır (her taramada aynı içerik)."""
    if (klasor / AD).exists():
        return
    _yaz(klasor, f"""
TAKİP: {tk.ad}
Kelimeler: {", ".join(tk.sorgular)}
Kaynaklar: {tk.ozet()}

BU KLASÖRDEKİ DOSYALAR
  Her tarama, yeni bir şey bulduysa tarih-saatli ayrı bir .md dosyası yazar:
      {tk.klasor_adi}_takip_2026-10-05_15-00.md  → 5 Ekim 15:00 taraması
  Dosyada yalnızca BİR ÖNCEKİ TARAMADAN BU YANA gelenler vardır; aynı konu ya da yorum
  iki dosyada tekrar etmez. Yeni bir şey yoksa dosya yazılmaz.

DOSYADAKİ KAYIT TÜRLERİ
  Yeni konu
      Başlığında ya da metninde kelime geçen, yeni açılmış konu (o ana kadarki tüm yorumlarıyla).
  Takipteki konuya yeni yorum
      Daha önce bir dosyaya girmiş konunun sonradan gelen yorumları.
  Kelime geçen yorum
      Başka bir konuda yazılmış, metninde kelime geçen yeni yorum.
  En çok yorumlu kayıt en üsttedir.

İLK TARAMA
  İlk tarama bir başlangıç noktası koyar ve yalnızca yakın geçmişi alır
  (takip formunda “İlk taramada ne kadar geriye bakılsın”, ör. son 1 gün). Eski konular alınmaz.

BİLGİSAYAR KAPALI KALIRSA
  Açıldıktan sonraki ilk tarama aradaki her şeyi tamamlar. Çok hareketli bir forum
  bölümünde aylarca ara verilirse en eski kısım okunamayabilir; rapor bunu belirtir.
  Bir site o sırada erişilemezse, o sitenin aralığı bir sonraki taramada yeniden denenir.

BAŞTAN BAŞLATMAK
  Şu dosyayı silin; bir sonraki tarama yeni bir başlangıç noktası koyar:
      {durum_dosyasi}
""")

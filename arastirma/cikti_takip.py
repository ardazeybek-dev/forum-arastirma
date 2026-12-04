"""Takip taramasının Markdown çıktısı: her tarama ayrı dosya, yalnızca bir önceki taramadan bu yana gelenler."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from . import beni_oku
from .bicim import kaynak_satiri, puan_etiketi, sayi, tarih, yorum_etiketi
from .cikti_md import _blok, _yorum
from .isle import Istatistik, Maskeleyici, _norm, _sirala, _temizle_yorumlar, kelime_deseni
from .model import tum_yorumlar

ETIKET = {"yeni": "Yeni konu", "takip": "Takipteki konuya yeni yorum", "kelime": "Kelime geçen yorum"}


def _adet(k) -> int:
    return sum(1 for _ in tum_yorumlar(k.yorumlar))


def hazirla(tk, ay, sonuclar: list) -> tuple[list, Istatistik, bool]:
    """Temizlik (bot, silinmiş, tekrar), sıralama ve kullanıcı adı maskeleme. Boş kalan kayıt atılır."""
    ist = Istatistik()
    mask = Maskeleyici(ay.kullanici_maskele)
    kayitlar = []
    for s in sonuclar:
        for r in s.kayitlar:
            k = r.konu
            k.yorumlar = _temizle_yorumlar(k.yorumlar, ist, {_norm(k.metin)} if r.tur == "yeni" else set())
            if r.tur == "yeni":
                _sirala(k.yorumlar)            # yeni konu: araştırma raporundaki gibi en beğenilen önce
            elif not k.yorumlar:
                continue
            kayitlar.append(r)
    # En çok yorumlu kayıt üstte; eşitlikte yeni konu önce, sonra en yeni
    kayitlar.sort(key=lambda r: (-_adet(r.konu), r.tur != "yeni", -r.konu.tarih))
    for r in kayitlar:                      # önce tüm adlar numaralansın (aynı kişi = aynı numara)
        k = r.konu
        if r.tur == "yeni":                 # konu sahibi yalnızca yeni konuda gösterilir
            k.yazar = mask.ad(k.yazar)
        for a in k.alintilar:
            a.yazar = mask.ad(a.yazar)
        for _, y in tum_yorumlar(k.yorumlar):
            if y.yazar != "—":
                y.yazar = mask.ad(y.yazar)
            for a in y.alintilar:
                a.yazar = mask.ad(a.yazar)
    for r in kayitlar:
        k = r.konu
        k.baslik = mask.metin(k.baslik)      # başlıkta da 'u/Ad', e-posta, telefon geçebilir
        k.metin = mask.metin(k.metin)
        for a in k.alintilar:
            a.metin = mask.metin(a.metin)
        for _, y in tum_yorumlar(k.yorumlar):
            y.metin = mask.metin(y.metin)
            for a in y.alintilar:
                a.metin = mask.metin(a.metin)
    return kayitlar, ist, mask.acik


def yaz(tk, ay, sonuclar: list, simdi: datetime) -> str:
    kayitlar, ist, maskeli = hazirla(tk, ay, sonuclar)
    desen = kelime_deseni(tk.vurgu_kelimeleri)
    ts = int(simdi.timestamp())
    L = [f"# {tk.ad} — Takip Taraması — {tarih(ts, saat=True)}", ""]

    L += ["## Özet", "",
          f"- **Takip edilen kelimeler:** {', '.join(f'“{x}”' for x in tk.sorgular)}"]
    if tk.haric:
        L.append(f"- **Hariç tutulan kelimeler:** {', '.join(tk.haric)}")
    if tk.min_yorum:
        L.append(f"- **En az yorum:** {tk.min_yorum} — kelimeye uyan yeni konu, yorum sayısı bu sayıya ulaştığı "
                 "taramada tüm yorumlarıyla bir kez dosyaya girer.")
    L += ["", "| Kaynak | Taranan aralık | Yeni konu | Takipteki konulara yeni yorum | Kelime geçen yorum | Durum |",
          "|---|---|---:|---:|---:|---|"]
    for s in sonuclar:
        bu = {id(r) for r in s.kayitlar}
        ks = [r for r in kayitlar if id(r) in bu]
        aralik = f"{tarih(s.bas, saat=True)} → {tarih(ts, saat=True)}" if s.bas else "—"
        if s.durum != "tamam":
            durum = f"✗ erişilemedi ({s.hata[:80]}); bu aralık sonraki taramada tekrar denenecek"
        else:
            durum = "✓ başlangıç noktası kondu" if s.ilk else "✓ tarandı"
            if s.eksik:
                durum += (" (çok fazla içerik vardı; devamı sonraki taramada)" if s.tur == "reddit" else
                          " (liste çok uzundu; en eski kısmı taranamadı — takibi daha sık taratın: Otomatik takip)")
        L.append(f"| {s.ad} | {aralik} | {sum(r.tur == 'yeni' for r in ks)} | "
                 f"{sum(_adet(r.konu) for r in ks if r.tur == 'takip')} | "
                 f"{sum(_adet(r.konu) for r in ks if r.tur == 'kelime')} | {durum} |")
    L += ["",
          "- **Bu dosya** yalnızca bir önceki taramadan bu yana gelen konu ve yorumları içerir; eski konular alınmaz.",
          "- **Kayıt türleri:** _Yeni konu_ — kelimeye uyan, yeni açılmış konu (tüm yorumlarıyla). "
          "_Takipteki konuya yeni yorum_ — daha önceki bir takip dosyasına girmiş konuya sonradan gelen yorumlar. "
          "_Kelime geçen yorum_ — başka bir konuda, metninde takip edilen kelime geçen yeni yorum.",
          "- **Sıralama:** en çok yorumu olan kayıt en üstte.",
          f"- **Temizlenen:** {sayi(ist.silinen)} silinmiş/boş yorum, {sayi(ist.bot)} bot mesajı, "
          f"{sayi(ist.tekrar_yorum)} tekrar yorum",
          "- **Kullanıcı adları:** " + ("maskelendi (aynı kişi = aynı numara; numaralar her dosyada yeniden başlar)"
                                       if maskeli else "açık"),
          ""]

    L += ["## İçindekiler", ""]
    for i, r in enumerate(kayitlar, 1):
        L.append(f"- T-{i:02d} · [{ETIKET[r.tur]}] {r.konu.baslik} — {r.konu.kaynak_ad} ({_adet(r.konu)} yorum)")
    L += ["", "---", ""]

    for i, r in enumerate(kayitlar, 1):
        k = r.konu
        et = puan_etiketi(k.kaynak)
        adet = _adet(k)
        L += [f"### T-{i:02d} · [{ETIKET[r.tur]}] {k.baslik}", "",
              f"**Kaynak:** {kaynak_satiri(k.kaynak, k.kaynak_ad)}  ", f"**Link:** {k.url}  "]
        if r.tur == "yeni":
            L += [f"**Açılış:** {tarih(k.tarih, saat=True)} · **{et}:** {sayi(k.puan)} · **Yorum:** {sayi(adet)} · "
                  f"**Açan:** {k.yazar}", ""]
            if k.metin.strip():
                L += ["**Konu metni:**", ""] + _blok(k.metin, desen, "> ") + [""]
            if k.eksik_yorum:
                L += [f"_Kaynakta {k.eksik_yorum} yorum daha var; bağlantıdan görülebilir._", ""]
        else:
            L += [f"**Bu taramada:** {sayi(adet)} yeni yorum"
                  + (f" · konunun toplam yorumu: {sayi(k.yorum_sayisi)}" if k.yorum_sayisi else "")
                  + (f" · konu açılışı: {tarih(k.tarih)}" if k.tarih else ""), ""]
            if k.metin.strip() and r.tur == "kelime":
                ozet = k.metin if len(k.metin) <= 600 else k.metin[:599].rsplit(" ", 1)[0] + "…"
                L += ["**Konu metni (kısaltılmış, bağlam için):**", ""] + _blok(ozet, desen, "> ") + [""]
        if k.yorumlar:
            L += [f"**{'Yorumlar' if r.tur == 'yeni' else 'Yeni yorumlar'} ({sayi(adet)}):**", ""]
            for y in k.yorumlar:
                L += _yorum(y, 0, desen, yorum_etiketi(k.kaynak))
            L.append("")
        L += ["---", ""]
    return "\n".join(L)


def dosya_yaz(tk, ay, sonuclar: list, simdi: datetime) -> Path:
    klasor: Path = tk.klasor
    klasor.mkdir(parents=True, exist_ok=True)
    dosya, n = klasor / f"{tk.klasor_adi}_takip_{simdi:%Y-%m-%d_%H-%M}.md", 1
    while dosya.exists():                # aynı dakikada ikinci tarama öncekini ezmesin
        n += 1
        dosya = klasor / f"{tk.klasor_adi}_takip_{simdi:%Y-%m-%d_%H-%M}_{n}.md"
    dosya.write_text(yaz(tk, ay, sonuclar, simdi), encoding="utf-8")
    beni_oku.takip(klasor, tk, ay.onbellek_klasoru / "takip" / f"{tk.klasor_adi}.json")
    return dosya

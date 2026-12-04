"""Markdown çıktı: insan okumasına ve bir analiz aracına yapıştırmaya uygun tek dosya."""
from __future__ import annotations

import re
from datetime import datetime

from .bicim import BOS_RAPOR, kaynak_satiri, kisalt, rapor_basligi, veri_notlari, parcala, puan_etiketi, sayi, tarih, yorum_etiketi
from .ayarlar import SIRALAMALAR
from .filtre import NEDEN
from .isle import kelime_deseni
from .model import Konu, Yorum, tum_yorumlar


def _kacis(satir: str) -> str:
    # Satır başındaki #, >, ---, sayılı liste gibi işaretler başlık/alıntı sanılmasın. Yorumdaki eşsiz ``` ya da
    # <!-- raporun geri kalanını kod bloğuna/gizli yoruma çevirmesin
    satir = re.sub(r"^(\s*)([#>]|[-=]{3,}|\d+\.\s|`{3,}|~{3,})", r"\1\\\2", satir)
    return satir.replace("<!--", "\\<!--")


def _vurgula(metin: str, desen) -> str:
    out = []
    for p, v in parcala(metin, desen):
        out.append(f"**{p}**" if v and "*" not in p else p)
    return "".join(out)


def _blok(metin: str, desen, girinti: str = "") -> list[str]:
    satirlar = []
    for s in metin.splitlines():
        s = _vurgula(_kacis(s.rstrip()), desen)
        satirlar.append(girinti + s if s else girinti.rstrip())
    return satirlar


def _yorum(y: Yorum, derinlik: int, desen, etiket: str) -> list[str]:
    g = "  " * derinlik
    ust = f"{g}- **{y.yazar}** · " + (f"{etiket.lower()} {y.puan} · " if etiket else "") + tarih(y.tarih)
    satir = [ust]
    for a in y.alintilar:
        satir.append(f"{g}  ↪ _{a.yazar or 'bir mesaj'} alıntısına yanıt:_ “{kisalt(a.metin, 140)}”")
    satir += _blok(y.metin, desen, g + "  ")
    if y.eksik_cevap:
        satir.append(f"{g}  _(+{y.eksik_cevap} cevap daha var; kaynakta görülebilir)_")
    for c in y.cocuklar:
        satir += _yorum(c, derinlik + 1, desen, etiket)
    return satir


def ayar_satirlari(ar) -> list[str]:
    """Araştırmanın hangi ayarlarla yapıldığı — analiz yapan kişi/araç bağlamı bilsin."""
    s = [f"- **Arama kelimeleri:** {', '.join(f'“{x}”' for x in ar.sorgular)}"]
    if ar.haric:
        s.append(f"- **Hariç tutulan kelimeler:** {', '.join(ar.haric)}")
    filtreler = [f"kaynak başına en fazla {ar.konu_sayisi} konu",
                 f"sıralama: {SIRALAMALAR[ar.siralama]}"]
    if ar.min_yorum:
        filtreler.append(f"en az {ar.min_yorum} yorumlu konular")
    if ar.tarih_metni:
        filtreler.append(f"tarih: {ar.tarih_metni}")
    s.append(f"- **Filtreler:** {' · '.join(filtreler)}")
    return s


def yaz(rapor: dict, olusturma: datetime) -> str:
    ist = rapor["ist"]
    ar = rapor["arastirma"]
    konular: list[Konu] = rapor["konular"]
    L: list[str] = []
    L += [f"# {ar.ad} — {rapor_basligi(ist)}: Araştırma Derlemesi — {tarih(int(olusturma.timestamp()))}", ""]

    # --- Özet --------------------------------------------------------
    L += ["## Özet", ""] + ayar_satirlari(ar) + ["",
          "| Kaynak | Bulunan | Alınan konu | Yorum/Mesaj | Durum |", "|---|---:|---:|---:|---|"]
    for ad, v in ist.kaynak.items():
        durum = "✓ toplandı" if v["durum"] == "tamam" else "✗ erişilemedi"
        L.append(f"| {ad} | {sayi(v['bulunan'])} | {sayi(v['konu'])} | {sayi(v['yorum'])} | {durum} |")
    L += [f"| **Toplam** | | **{sayi(ist.konu)}** | **{sayi(ist.yorum)}** | |", ""]
    L += [f"- **Oluşturulma:** {tarih(int(olusturma.timestamp()), saat=True)}",
          "- **Konu seçimi:** Başlığında aranan kelimeler geçen konular alındı (Reddit / Hacker News'te konu "
          "metninde birbirine yakın geçenler de); nasıl, ne, için gibi soru kelimeleri sayılmadı.",
          f"- **Filtreyle elenen:** {elenen_metni(ist)}",
          f"- **Elenen tekrar:** {sayi(ist.tekrar_konu)} konu, {sayi(ist.tekrar_yorum)} yorum",
          f"- **Temizlenen:** {sayi(ist.silinen)} silinmiş/boş yorum, {sayi(ist.bot)} bot mesajı",
          f"- **Kullanıcı adları:** {'maskelendi (aynı kişi = aynı numara)' if rapor['maskeli'] else 'açık'}",
          "- **Biçim:** Anahtar kelimeler **kalın**. Yorumlar puana göre sıralı; girinti kimin kime "
          "cevap verdiğini gösterir. ↪ işareti alıntılanan mesajı kısaca hatırlatır (tam metin tekrar edilmez)."]
    if ist.eksik_yorum:
        L.append(f"- **Not:** Kaynakta {sayi(ist.eksik_yorum)} yorum daha var; site tek seferde "
                 "göstermediği için alınamadı (konu altlarında ayrıca belirtildi).")
    if rapor.get("baglantilar"):
        L.append(f"- **Paylaşılan bağlantılar:** {sayi(len(rapor['baglantilar']))} farklı kanal/site/hesap; "
                 "kaç kişinin paylaştığı ve hangi gerekçeyle, raporun sonundaki “Paylaşılan Bağlantılar” bölümünde.")
    notlar = veri_notlari(ist)
    if notlar:
        L.append("- **Veri yolu:** " + " · ".join(notlar))
    yarim = [ad for ad, v in ist.kaynak.items() if v.get("yarim")]
    if yarim:
        L.append(f"- **Not:** Araştırma yarıda durduruldu; {', '.join(yarim)} kaynağından yalnız durdurulana kadar "
                 "alınan konular var. Aynı araştırma yeniden çalıştırılınca kaldığı yerden devam eder.")
    for ad, v in ist.kaynak.items():
        if v["durum"] != "tamam":
            L.append(f"- **{ad}:** bu çalıştırmada siteye erişilemedi ({v.get('hata') or 'bilinmiyor'}).")
    L.append("")
    if not konular:     # boş "İçindekiler" ile biten dosya kullanıcıya bir şey anlatmıyordu
        L += [f"> **{BOS_RAPOR}**", ""]

    # --- İçindekiler ---------------------------------------------------
    L += ["## İçindekiler", ""]
    no = {id(k): i for i, k in enumerate(konular, 1)}
    for ad in ist.kaynak:
        ks = [k for k in konular if k.kaynak_ad == ad]
        if not ks:
            continue
        L.append(f"- **{ad}** ({len(ks)} konu)")
        for k in ks:
            L.append(f"  - K-{no[id(k)]:02d} · {k.baslik} ({sum(1 for _ in tum_yorumlar(k.yorumlar))} yorum)")
    L += ["", "---", ""]

    # --- Konular -------------------------------------------------------
    for ad in ist.kaynak:
        ks = [k for k in konular if k.kaynak_ad == ad]
        if not ks:
            continue
        L += [f"## {ad}", ""]
        for k in ks:
            desen = kelime_deseni(k.anahtar_kelimeler)
            et = puan_etiketi(k.kaynak)
            adet = sum(1 for _ in tum_yorumlar(k.yorumlar))
            L += [f"### K-{no[id(k)]:02d} · {k.baslik}", "",
                  f"**Kaynak:** {kaynak_satiri(k.kaynak, k.kaynak_ad)}  ",
                  f"**Link:** {k.url}  ",
                  f"**Tarih:** {tarih(k.tarih)} · **{et}:** {sayi(k.puan)} · **Yorum:** {sayi(adet)} · "
                  f"**Açan:** {k.yazar}", ""]
            if k.metin.strip():
                L += ["**Konu metni:**", ""] + _blok(k.metin, desen, "> ") + [""]
            if k.yorumlar:
                L += [f"**Yorumlar ({sayi(adet)}):**", ""]
                for y in k.yorumlar:
                    L += _yorum(y, 0, desen, yorum_etiketi(k.kaynak))
                L.append("")
            if k.eksik_yorum:
                L += [f"_Kaynakta {k.eksik_yorum} yorum daha var; bağlantıdan görülebilir._", ""]
            L += ["---", ""]

    # --- Öne çıkanlar --------------------------------------------------
    L += ["## Öne Çıkanlar", "", "### En çok oy/beğeni alan 10 yorum", ""]
    for i, (k, y) in enumerate(rapor["en_iyi_yorum"], 1):
        L.append(f"{i}. " + (f"**{puan_etiketi(k.kaynak)} {y.puan}** · " if yorum_etiketi(k.kaynak) else "")
                 + f"{y.yazar} · K-{no[id(k)]:02d} "
                 f"[{kisalt(k.baslik, 60)}]({k.url})  ")
        L.append(f"   “{kisalt(y.metin, 280)}”")
    L += ["", "### En çok tartışılan 5 konu", ""]
    for i, k in enumerate(rapor["en_tartisilan"], 1):
        L.append(f"{i}. [{k.baslik}]({k.url}) — {k.kaynak_ad}, "
                 f"{sayi(sum(1 for _ in tum_yorumlar(k.yorumlar)))} yorum")
    L.append("")
    L += baglanti_satirlari(rapor.get("baglantilar") or [])
    return "\n".join(L)


def elenen_metni(ist) -> str:
    """Kaynakların elenme sayıları nedenine göre: rapor yalnız 'konuyla ilgisiz' olanları sayıyordu; az yorum, tarih
    dışı, hariç kelime ve kaldırılmış konular da kullanıcının 'neden bu kadar az konu geldi' sorusunun cevabı."""
    top: dict[str, int] = {}
    for v in ist.kaynak.values():
        for k, n in (v.get("elenen") or {}).items():
            top[k] = top.get(k, 0) + (n or 0)
    parca = [f"{ad}: {sayi(top[k])}" for k, ad in NEDEN.items() if top.get(k)]
    return " · ".join(parca) + " konu" if parca else "yok"


BAGLANTI_NOTU = ("Konu metinlerinde ve yorumlarda verilen dış bağlantılar (kanal, site, video, hesap). "
                 "Aynı kanala/hesaba giden farklı linkler tek satırda birleştirildi. **Kişi** = kaç farklı kullanıcı "
                 "paylaştı, **Kez** = toplam kaç kez geçti. Forumun kendi sayfaları ve görseller sayılmadı. "
                 "Altındaki cümleler linki paylaşanın yanına yazdığı açıklamadır (🔗 = linkin yeri).")


def baglanti_satirlari(liste: list[dict], n: int = 60) -> list[str]:
    if not liste:
        return []
    L = ["## Paylaşılan Bağlantılar", "", BAGLANTI_NOTU, "",
         f"Toplam {sayi(len(liste))} farklı bağlantı" + (f"; en çok paylaşılan {n} tanesi:" if len(liste) > n else ":"), ""]
    for i, d in enumerate(liste[:n], 1):
        konular = ", ".join(f"K-{x:02d}" for x in d["konu"] if x)
        L.append(f"{i}. **{d['ad']}** — {d['kisi']} kişi · {d['kez']} kez · {konular}  ")
        L.append(f"   <{d['url']}>")
        for v in d.get("videolar") or []:
            L.append(f"   - ▶ [{v['baslik']}]({v['url']})")
        for c in d["cumle"]:
            L.append(f"   - “{c}”")
    L.append("")
    return L

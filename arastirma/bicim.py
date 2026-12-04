"""Çıktı biçimlerinin ortak yardımcıları."""
from __future__ import annotations

import re
from datetime import datetime

AYLAR = ["Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz", "Ağustos",
         "Eylül", "Ekim", "Kasım", "Aralık"]
KAYNAK_ADI = {"reddit": "Reddit", "techolay": "Techolay Forum", "xenforo": "Forum", "donanimhaber": "Forum",
              "hackernews": "Hacker News"}


BOS_RAPOR = ("Bu aramada hiç konu bulunamadı. Daha kısa ya da daha genel kelimeler deneyin (ör. “fon krizi” yerine "
             "“fon”) ya da başka kaynak seçin. Global kaynaklar İngilizcedir; Türkçe kelimeyle sonuç çıkmaz.")


def tarih(ts: int, saat: bool = False) -> str:
    if not ts:
        return "—"
    d = datetime.fromtimestamp(ts)
    s = f"{d.day} {AYLAR[d.month - 1]} {d.year}"
    return s + f" {d:%H:%M}" if saat else s


def sayi(n: int) -> str:
    return f"{n:,}".replace(",", ".")


URL = re.compile(r"(?:https?://|www\.)\S+")


def parcala(metin: str, desen: re.Pattern | None) -> list[tuple[str, bool]]:
    """Metni (parça, vurgulu_mu) listesine böler — md/docx/html aynı vurguyu kullanır. Linkler vurgulanmaz."""
    if not desen or not metin:
        return [(metin, False)]
    out, son = [], 0
    for u in URL.finditer(metin):
        out += _parcala(metin[son:u.start()], desen) + [(u.group(0), False)]
        son = u.end()
    return [p for p in out + _parcala(metin[son:], desen) if p[0]]


def _parcala(metin: str, desen: re.Pattern) -> list[tuple[str, bool]]:
    out, son = [], 0
    for m in desen.finditer(metin):
        if m.start() > son:
            out.append((metin[son:m.start()], False))
        out.append((m.group(0), True))
        son = m.end()
    if son < len(metin):
        out.append((metin[son:], False))
    return out


def kisalt(s: str, n: int) -> str:
    s = " ".join(s.split())
    return s if len(s) <= n else s[: n - 1].rsplit(" ", 1)[0] + "…"


def kaynak_satiri(kaynak: str, kaynak_ad: str) -> str:
    genel = KAYNAK_ADI.get(kaynak, kaynak)
    return genel if kaynak_ad.lower() in genel.lower() else f"{genel} · {kaynak_ad}"


def rapor_basligi(ist) -> str:
    """Bu çalıştırmada gerçekten veri gelen kaynak türlerine göre başlık."""
    turler = {v["tur"] for v in ist.kaynak.values() if v["durum"] == "tamam" and v["konu"]}
    if turler == {"reddit"}:
        return "Reddit Tartışmaları"
    if turler == {"hackernews"}:
        return "Hacker News Tartışmaları"
    if "reddit" in turler:
        return "Forum ve Reddit Tartışmaları"
    return "Forum Tartışmaları"


ARSIV_PUAN_NOTU = ("Reddit puanları Arctic Shift arşivinin kaydettiği değerdir (paylaşımdan yaklaşık 1,5 gün "
                   "sonra alınır); Reddit'teki anlık puandan farklı olabilir.")


def veri_notlari(ist) -> list[str]:
    notlar = [f"{ad}: {v['veri_yolu']}" for ad, v in ist.kaynak.items() if v.get("veri_yolu")]
    if any(v.get("veri_yolu", "") and "Arctic" in v["veri_yolu"] for v in ist.kaynak.values()):
        notlar.append(ARSIV_PUAN_NOTU)
    return notlar


def yorum_etiketi(kaynak: str) -> str:
    """Yorum puanının etiketi; kaynak yorum puanı vermiyorsa (Hacker News) boş: puan hiç yazılmaz."""
    return "" if kaynak == "hackernews" else puan_etiketi(kaynak)


def puan_etiketi(kaynak: str) -> str:
    return "Puan" if kaynak in ("reddit", "hackernews") else "Beğeni"

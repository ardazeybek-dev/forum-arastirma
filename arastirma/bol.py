"""Büyük Markdown derlemesini bir analiz aracına tek seferde yapıştırılabilecek parçalara böler.

Konular bölünmez; bir parça sınırı aşacaksa konu bir sonraki parçaya geçer.
"""
from __future__ import annotations

import re

KONU = re.compile(r"^### (K-\d+)", re.M)
EK = re.compile(r"^## (Öne Çıkanlar|Paylaşılan Bağlantılar)$", re.M)      # konulardan sonraki bölümler
KAYNAK = re.compile(r"^## (?!Özet|İçindekiler|Öne Çıkanlar|Paylaşılan Bağlantılar)(.+)$", re.M)
UST_YORUM = re.compile(r"^- \*\*", re.M)      # konunun üst düzey yorumu (cevaplar girintili)
UST_PAYI = 200     # her parçanın başına eklenen başlık + "Bölüm i/n" satırı


def _konu_bol(d: str, sinir: int) -> list[str]:
    """Tek başına sınırı aşan konu (binlerce yorumlu megathread) üst düzey yorumların arasından bölünür; devam
    parçası konunun başlığını '(devam)' ekiyle tekrar yazar. Cevaplar üst yorumundan ayrılmaz."""
    if len(d) <= sinir or not d.startswith("### K-"):
        return [d]
    kesim = [m.start() for m in UST_YORUM.finditer(d)]
    if not kesim:
        return [d]
    bloklar = [d[a:b] for a, b in zip([0] + kesim, kesim + [len(d)])]
    devam = f"{d.splitlines()[0]} (devam)\n\n**Yorumlar (devam):**\n\n"
    parcalar = [bloklar[0]]
    for b in bloklar[1:]:
        if len(parcalar[-1]) + len(b) > sinir:
            parcalar.append(devam)
        parcalar[-1] += b
    return parcalar


def bol(md: str, sinir: int) -> list[str]:
    """md'yi en fazla `sinir` karakterlik parçalara böler (tek konu sınırı aşıyorsa tek başına kalır)."""
    ilk = KAYNAK.search(md)
    if not ilk or len(md) <= sinir:
        return [md]
    baslik = md.splitlines()[0]

    # Gövdeyi konu (### K-..), kaynak (## ..) ve ek bölüm (Öne Çıkanlar, Paylaşılan Bağlantılar) başlıklarından dilimle
    kesimler = sorted({m.start() for m in KONU.finditer(md, ilk.start())}
                      | {m.start() for m in KAYNAK.finditer(md, ilk.start())}
                      | {m.start() for m in EK.finditer(md, ilk.start())})
    kesimler.append(len(md))
    dilimler = [p for a, b in zip(kesimler, kesimler[1:]) for p in _konu_bol(md[a:b], sinir - UST_PAYI)]

    # 1. parçaya özet ve içindekiler de girer: sınır hesabına baştan katılır
    on = md[: ilk.start()]
    parcalar: list[list[str]] = [[]]
    boy = len(on) + UST_PAYI
    for d in dilimler:
        if parcalar[-1] and boy + len(d) > sinir:
            parcalar.append([])
            boy = UST_PAYI
        parcalar[-1].append(d)
        boy += len(d)

    toplam = len(parcalar)
    sonuc = []
    kaynak = ""
    for i, p in enumerate(parcalar, 1):
        govde = "".join(p)
        konular = KONU.findall(govde)
        ekler = EK.findall(govde)
        aralik = " · ".join(([f"{konular[0]} – {konular[-1]}"] if konular else []) + ekler) or "devam"
        # Parça bir kaynağın ortasından başlıyorsa hangi kaynağa ait olduğunu tekrar yaz
        devam = "" if govde.startswith("## ") else f"## {kaynak} (devam)\n\n"
        bulunan = KAYNAK.findall(govde)
        if bulunan:
            kaynak = bulunan[-1].strip()
        ust = (f"{baslik}\n\n_Bölüm {i}/{toplam} · {aralik}. Tam liste ve özet için 1. bölüme bakın._\n\n")
        sonuc.append(ust + devam + govde.rstrip() + "\n")
    # İlk parçaya özet ve içindekileri ekle
    on = on.replace(
        baslik, f"{baslik}\n\n_Bu derleme bir analiz aracına sığması için {toplam} bölüme ayrıldı; bu 1. bölüm._", 1)
    sonuc[0] = on + sonuc[0].split("\n\n", 2)[2]
    return sonuc

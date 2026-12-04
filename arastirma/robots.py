"""robots.txt okuyucu. Python'un urllib.robotparser'ı yol ortasındaki '*' ve sondaki '$' kalıplarını desteklemiyor
(ör. Technopat: 'Disallow: /*?order=*'); bu yüzden Google'ın kurallarıyla küçük bir eşleştirici:
en uzun eşleşen kural kazanır, eşitlikte Allow kazanır."""
from __future__ import annotations

import re
from urllib.parse import urlparse


class Robots:
    def __init__(self, metin: str = "", ajan: str = "*"):
        self.kurallar: list[tuple[bool, str, re.Pattern]] = []    # (izin, ham kalıp, desen)
        self.bekleme: float | None = None
        gruplar: list[tuple[list[str], list[tuple[str, str]]]] = []
        ajanlar: list[str] = []
        satirlar: list[tuple[str, str]] = []
        son_ajan = False
        # Başta BOM varsa ilk satır '﻿user-agent' okunur ve tüm kurallar yok sayılırdı
        for ham in metin.lstrip("﻿").splitlines():
            satir = ham.split("#", 1)[0].strip()
            if ":" not in satir:
                continue
            ad, deger = (x.strip() for x in satir.split(":", 1))
            ad = ad.lower()
            if ad == "user-agent":
                if not son_ajan and ajanlar:
                    gruplar.append((ajanlar, satirlar))
                    ajanlar, satirlar = [], []
                ajanlar.append(deger.lower())
                son_ajan = True
            elif ajanlar:                 # ilk User-agent satırından önceki kurallar hiçbir gruba ait değildir
                satirlar.append((ad, deger))
                son_ajan = False
        if ajanlar:
            gruplar.append((ajanlar, satirlar))

        # Bize özel grup yoksa '*' grupları (birden fazla '*' grubu varsa hepsi birleşir)
        bizim = [s for a, s in gruplar if ajan.lower() in a and ajan != "*"] or [s for a, s in gruplar if "*" in a]
        for satirlar in bizim:
            for ad, deger in satirlar:
                if ad in ("allow", "disallow") and deger:
                    self.kurallar.append((ad == "allow", deger, self._desen(deger)))
                elif ad == "crawl-delay":
                    try:
                        self.bekleme = max(self.bekleme or 0, float(deger))
                    except ValueError:
                        pass

    @staticmethod
    def _desen(kalip: str) -> re.Pattern:
        son = kalip.endswith("$")
        govde = re.escape(kalip.rstrip("$")).replace(r"\*", ".*")
        return re.compile(govde + ("$" if son else ""))

    def izinli(self, url: str) -> bool:
        p = urlparse(url)
        yol = (p.path or "/") + (f"?{p.query}" if p.query else "")
        en_iyi: tuple[int, bool] | None = None
        for izin, kalip, desen in self.kurallar:
            if desen.match(yol):
                aday = (len(kalip), izin)
                if en_iyi is None or aday > en_iyi:
                    en_iyi = aday
        return True if en_iyi is None else en_iyi[1]

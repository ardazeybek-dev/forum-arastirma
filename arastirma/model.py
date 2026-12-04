"""Kaynaktan bağımsız ortak veri yapısı: her kaynak modülü Konu listesi döndürür."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

ANMA = "⟦@{}⟧"     # metindeki kullanıcı anması; çıktı aşamasında maskelenir ya da "@ad" olur


@dataclass
class Alinti:
    yazar: str
    metin: str


@dataclass
class Yorum:
    id: str
    yazar: str
    tarih: int                 # unix zaman damgası
    puan: int
    metin: str
    alintilar: list[Alinti] = field(default_factory=list)
    cocuklar: list["Yorum"] = field(default_factory=list)
    eksik_cevap: int = 0       # açılamayan alt cevap sayısı (Reddit "more")


@dataclass
class Konu:
    kaynak: str                # "reddit" | "techolay"
    kaynak_ad: str             # "r/Yatirim", "Techolay"
    id: str
    baslik: str
    url: str
    yazar: str
    tarih: int
    puan: int
    yorum_sayisi: int          # sitenin bildirdiği sayı
    metin: str
    alintilar: list[Alinti] = field(default_factory=list)
    yorumlar: list[Yorum] = field(default_factory=list)
    eksik_yorum: int = 0
    anahtar_kelimeler: list[str] = field(default_factory=list)
    sira: int = 0              # kaynaktaki alaka sırası (küçük = daha alakalı)

    def sozluk(self) -> dict:
        return asdict(self)


@dataclass
class Aday:
    """Aramada bulunan, yorumları henüz çekilmemiş konu. Filtreler bunun üzerinde çalışır (gereksiz istek olmasın)."""
    kaynak: str                # "reddit" | "xenforo" | "donanimhaber"
    kaynak_ad: str
    id: str
    baslik: str
    url: str
    yorum: int                 # sitenin bildirdiği yorum sayısı; -1 = bilinmiyor
    tarih: int                 # açılış zamanı; 0 = bilinmiyor
    sira: int = 0
    metin: str = ""            # biliniyorsa ilk mesaj (hariç kelime kontrolü için)
    son_mesaj: int = 0         # biliniyorsa son mesaj zamanı
    son_sayfa: int = 0         # biliniyorsa konunun sayfa sayısı (takip: yeni mesajlar son sayfadan geriye okunur)


def yorum_from(d: dict) -> Yorum:
    return Yorum(
        **{k: v for k, v in d.items() if k not in ("alintilar", "cocuklar")},
        alintilar=[Alinti(**a) for a in d.get("alintilar", [])],
        cocuklar=[yorum_from(c) for c in d.get("cocuklar", [])],
    )


def konu_from(d: dict) -> Konu:
    return Konu(
        **{k: v for k, v in d.items() if k not in ("alintilar", "yorumlar")},
        alintilar=[Alinti(**a) for a in d.get("alintilar", [])],
        yorumlar=[yorum_from(y) for y in d.get("yorumlar", [])],
    )


def tum_yorumlar(yorumlar: list[Yorum]):
    """Ağaçtaki tüm yorumları (derinlik, yorum) olarak sırayla gezer."""
    yigin = [(0, y) for y in reversed(yorumlar)]
    while yigin:
        d, y = yigin.pop()
        yield d, y
        yigin.extend((d + 1, c) for c in reversed(y.cocuklar))

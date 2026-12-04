"""Takip modu: bir kaynağı sürekli izler, her taramada yalnızca bir önceki taramadan bu yana gelenleri yazar.

Kurallar:
  • Eski konular alınmaz. İlk tarama bir başlangıç noktası koyar (takibin 'baslangic' ayarı, varsayılan son 1 gün);
    sonraki taramalar yalnızca son taramadan bu yana gelen yeni konu ve yorumları alır. Bilgisayar kapalı kaldıysa
    açılıştaki ilk tarama aradaki her şeyi tamamlar.
  • Kelimeye uyan HER yeni konu ve yorum alınır:
      - yeni konu: başlığında/metninde kelime geçen, başlangıç noktasından sonra açılmış konu (tüm yorumlarıyla);
      - takipteki konuya yeni yorum: daha önce dosyaya girmiş konunun sonradan gelen yorumları;
      - kelime geçen yorum: başka bir konuda, metninde kelime geçen yeni yorum.
  • min_yorum verilirse kelimeye uyan yeni konu, yorum sayısı o sayıya ulaştığı taramada (bir kez) tüm yorumlarıyla
    dosyaya girer; o zamana kadar konunun yorumları tek tek de alınmaz.
  • Dosyada en çok yorumlu kayıt en üsttedir.

Durum dosyası (veri/takip/<takip adı>.json) kaynak başına tutulur ve yalnızca çıktı dosyası yazıldıktan sonra
güncellenir; bir kaynak hata verirse yalnızca o kaynağın durumu ilerlemez, sonraki taramada aynı aralık tekrar denenir.
Takip taraması önbelleği kullanmaz: her istek sitenin o anki hâlini görür.
"""
from __future__ import annotations

import copy
import html
import json
import logging
import os
import time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from . import cikti_takip, filtre
from .ag import EngelHatasi, MesgulHatasi
from .ayarlar import Ayarlar, Takip
from .calistir import Istemciler, toplayicilar
from .isle import bot_mu, kelime_deseni, SILINMIS
from .model import Aday, Konu, Yorum, tum_yorumlar
from .reddit import ARSIV, KOK, md_sade

log = logging.getLogger("arastirma")

REDDIT_ORTUSME = 6 * 3600     # arşiv yeni kayıtları birkaç dakika gecikmeyle alır; geriye bu kadar bakılır (id ile tekrar elenir)
FORUM_ORTUSME = 3600          # forum listesi anlıktır; saat farkı/kayma payı
AKIS_TAVANI = 300             # tek taramada arşivden en fazla 300 × 100 kayıt; fazlası sonraki taramaya kalır
KONU_SAYFA_TAVANI = 20        # forum konusunda yeni mesajlar için geriye en fazla bu kadar sayfa okunur
IZLEME_OMRU = 30 * 86400      # min_yorum'a ulaşmayı bekleyen konu bu süreden sonra bırakılır
KONU_OMRU = 60 * 86400        # dosyaya girmiş konunun yeni yorumları, son hareketten bu kadar sonra izlenmez


class TakipMesgul(RuntimeError):
    """Aynı takip şu anda başka bir pencerede/zamanlanmış görevde çalışıyor."""


@dataclass
class Kayit:
    tur: str                  # "yeni" | "takip" | "kelime"
    konu: Konu


@dataclass
class KaynakSonucu:
    ad: str
    tur: str
    adres: str
    durum: str = "tamam"      # "tamam" | "erisilemedi"
    hata: str = ""
    bas: int = 0              # taranan aralığın başı
    ilk: bool = False         # bu kaynağın ilk taraması (başlangıç noktası kondu)
    eksik: bool = False       # tavana takıldı (Reddit: devamı sonraki taramada; forum: eski kısım okunamadı)
    istek: int = 0
    sure_sn: int = 0
    kayitlar: list[Kayit] = field(default_factory=list)


# ---- durum dosyası ve kilit --------------------------------------------------
def durum_yolu(tk: Takip, ay: Ayarlar) -> Path:
    return ay.onbellek_klasoru / "takip" / f"{tk.klasor_adi}.json"


def durum_yukle(yol: Path) -> dict:
    if not yol.exists():
        return {"kaynaklar": {}}
    try:
        d = json.loads(yol.read_text(encoding="utf-8"))
        if isinstance(d, dict) and isinstance(d.get("kaynaklar"), dict):
            return d
    except (ValueError, OSError):
        pass
    bozuk = yol.with_name(yol.stem + f"_bozuk_{datetime.now():%Y%m%d%H%M%S}.json")
    yol.replace(bozuk)
    log.warning("Takip durum dosyası okunamadı (%s olarak saklandı); başlangıç noktası yeniden konacak.", bozuk.name)
    return {"kaynaklar": {}}


def durum_kaydet(yol: Path, d: dict) -> None:
    """Önce geçici dosyaya yazılır, sonra yer değiştirilir: tarama sırasında elektrik kesilse de dosya bozulmaz."""
    yol.parent.mkdir(parents=True, exist_ok=True)
    gecici = yol.with_suffix(".tmp")
    gecici.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(gecici, yol)


class Kilit:
    """İşletim sistemi dosya kilidi: süreç nasıl biterse bitsin (pencere kapatıldı, bilgisayar kapandı) kilit
    kendiliğinden kalkar; yarıda kalan tarama sonrakini engellemez."""

    def __init__(self, yol: Path):
        self.yol = yol
        self.dosya = None

    def __enter__(self):
        self.yol.parent.mkdir(parents=True, exist_ok=True)
        self.dosya = open(self.yol, "a+b")  # noqa: SIM115 — kilit süresince açık kalmalı
        try:
            self.dosya.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(self.dosya.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.dosya, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.dosya.close()
            raise TakipMesgul from None
        return self

    def __exit__(self, *_):
        try:
            self.dosya.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(self.dosya.fileno(), msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
        self.dosya.close()


def _gecersiz(y: Yorum) -> bool:
    """Bot mesajı ya da silinmiş yorum: ne sayılır ne de dosyaya girer."""
    return bot_mu(y) or (y.metin or "").strip() in SILINMIS


# ---- Reddit (Arctic Shift arşivi) ------------------------------------------
def _akis(rd, uc: str, sub: str, after: int) -> tuple[list[dict], bool]:
    """after'dan sonra gelen konu/yorumlar, eskiden yeniye. İkinci değer: tavana takıldı (devamı sonraki taramada)."""
    out, gorulen = [], set()
    for _ in range(AKIS_TAVANI):
        veri = rd.arsiv_json(f"{ARSIV}/{uc}/search", {"subreddit": sub, "after": after, "limit": 100, "sort": "asc"})
        yeni = [x for x in veri if x["id"] not in gorulen]
        gorulen.update(x["id"] for x in yeni)
        out += yeni
        if len(veri) < 100:
            return out, False
        son = int(veri[-1]["created_utc"])
        # Sayfa sınırında aynı saniyede birden çok kayıt olabilir: bir saniye geriden devam edilir, id ile elenir
        after = son - 1 if yeni and son - 1 > after else son
    return out, True


def _reddit_kabuk(t, kid: str, yorumlar: list[Yorum]) -> Konu:
    p = t.rd._meta.get(kid) or {}
    metin = md_sade(p.get("selftext") or "")[0]
    return Konu(kaynak="reddit", kaynak_ad=t.ad, id=kid, baslik=html.unescape(p.get("title") or kid),
                url=KOK + p["permalink"] if p.get("permalink") else f"{KOK}/r/{t.sub}/comments/{kid}/",
                yazar=p.get("author") or "?", tarih=int(p.get("created_utc") or 0), puan=int(p.get("score") or 0),
                yorum_sayisi=int(p.get("num_comments") or 0), metin=metin,
                yorumlar=sorted(yorumlar, key=lambda y: y.tarih))


def reddit_tara(t, tk: Takip, d: dict, simdi: int, sonuc: KaynakSonucu) -> None:
    rd = t.rd
    sonuc.ilk = "imlec_konu" not in d
    taban = d.setdefault("baslangic", tk.baslangic)      # ilk taramada konan başlangıç noktası sabit kalır
    imlec_k = d.get("imlec_konu", taban)
    imlec_y = d.get("imlec_yorum", taban)
    pay = 0 if sonuc.ilk else REDDIT_ORTUSME
    sonuc.bas = d.get("son_tarama", taban)
    gorulen: dict = d.setdefault("gorulen", {})
    konular: dict = d.setdefault("konular", {})
    haric = kelime_deseni(tk.haric)

    # 1) Yeni konular
    postlar, dolu_k = _akis(rd, "posts", t.sub, imlec_k - pay)
    en_yeni_k = imlec_k
    for p in postlar:
        ts = int(p["created_utc"])
        en_yeni_k = max(en_yeni_k, ts)
        rd._meta[p["id"]] = p
        if p["id"] in gorulen or p["id"] in konular or ts <= taban:
            continue
        gorulen[p["id"]] = ts
        metin = f"{html.unescape(p.get('title') or '')}\n{p.get('selftext') or ''}"
        if haric and haric.search(metin):
            konular[p["id"]] = {"d": "haric", "t": ts}
        elif filtre.alakali(html.unescape(p.get("title") or ""), p.get("selftext") or "", tk.sorgular):
            konular[p["id"]] = {"d": "izleniyor", "n": 0, "t": ts}

    # 2) Yeni yorumlar: takipteki konulara, sayaçlara ve kelime eşleşmesine dağıtılır
    yorumlar, dolu_y = _akis(rd, "comments", t.sub, imlec_y - pay)
    en_yeni_y = imlec_y
    takip_yorum: dict[str, list[Yorum]] = defaultdict(list)
    kelime_yorum: dict[str, list[Yorum]] = defaultdict(list)
    for c in yorumlar:
        ts = int(c["created_utc"])
        en_yeni_y = max(en_yeni_y, ts)
        if c["id"] in gorulen or ts <= taban:
            continue
        gorulen[c["id"]] = ts
        kid = c.get("link_id", "").removeprefix("t3_")
        y = rd._yorum({**c, "replies": None}, c.get("link_id", ""))
        if _gecersiz(y):
            continue
        k = konular.get(kid)
        if k and k["d"] == "izleniyor":
            k["n"] = k.get("n", 0) + 1
        elif k and k["d"] == "raporlandi":
            takip_yorum[kid].append(y)
            k["t"] = ts
        elif k and k["d"] == "haric":
            continue
        elif filtre.metin_eslesir(y.metin, tk.sorgular) and not (haric and haric.search(y.metin)):
            kelime_yorum[kid].append(y)

    # 3) Kayıtlar
    hazir = [kid for kid, k in konular.items() if k["d"] == "izleniyor" and k.get("n", 0) >= tk.min_yorum]
    rd._meta_yukle(hazir + list(takip_yorum) + list(kelime_yorum))      # başlık ve adresler
    for kid in hazir:
        p = rd._meta.get(kid)
        if not p:
            log.warning("%s: %s konusunun bilgisi arşivde yok, sonraki taramada tekrar denenecek", t.ad, kid)
            continue
        agac = rd.arsiv_json(f"{ARSIV}/comments/tree", {"link_id": kid, "limit": 9999})
        yorum_agaci, eksik = rd._agac(agac, "t3_" + kid)
        konu = rd._konu(p, t.ad, yorum_agaci, eksik)
        for _, y in tum_yorumlar(konu.yorumlar):
            gorulen[y.id] = y.tarih
        konu.yorum_sayisi = max(konu.yorum_sayisi, sum(1 for _ in tum_yorumlar(konu.yorumlar)))
        konular[kid] = {"d": "raporlandi", "t": simdi}
        takip_yorum.pop(kid, None)
        sonuc.kayitlar.append(Kayit("yeni", konu))
    for kid, ys in takip_yorum.items():
        sonuc.kayitlar.append(Kayit("takip", _reddit_kabuk(t, kid, ys)))
    for kid, ys in kelime_yorum.items():
        sonuc.kayitlar.append(Kayit("kelime", _reddit_kabuk(t, kid, ys)))

    # 4) İmleçler ve temizlik. İmleç hiçbir zaman şimdiki zamanı geçmez.
    d["son_tarama"] = simdi
    d["imlec_konu"] = min(en_yeni_k, simdi)
    d["imlec_yorum"] = min(en_yeni_y, simdi)
    sonuc.eksik = dolu_k or dolu_y
    alt = min(d["imlec_konu"], d["imlec_yorum"]) - REDDIT_ORTUSME - 3600
    d["gorulen"] = {i: ts for i, ts in gorulen.items() if ts >= alt}
    d["konular"] = {i: k for i, k in konular.items()
                    if simdi - k["t"] < (IZLEME_OMRU if k["d"] == "izleniyor" else KONU_OMRU)}


# ---- Forumlar (XenForo, DonanımHaber) ----------------------------------------
def _yeni_mesajlar(t, a: Aday, sinir: int, gorulen: dict) -> list[Yorum]:
    """Konunun son sayfasından geriye doğru okur; sinir'dan yeni ve daha önce görülmemiş mesajları döndürür."""
    out: list[Yorum] = []
    son = max(a.son_sayfa, 1)
    for p in range(son, max(son - KONU_SAYFA_TAVANI, 0), -1):
        ms = t.sayfa_mesajlari(a, p)
        out = [m for m in ms if m.tarih > sinir and m.id not in gorulen] + out
        if not ms or min(m.tarih for m in ms) <= sinir:
            break
    return out


def forum_tara(t, tk: Takip, d: dict, simdi: int, sonuc: KaynakSonucu) -> None:
    sonuc.ilk = "imlec" not in d
    taban = d.setdefault("baslangic", tk.baslangic)      # ilk taramada konan başlangıç noktası sabit kalır
    imlec = d.get("imlec", taban)
    alt = imlec if sonuc.ilk else imlec - FORUM_ORTUSME
    sonuc.bas = d.get("son_tarama", taban)
    gorulen: dict = d.setdefault("gorulen", {})
    konular: dict = d.setdefault("konular", {})
    haric = kelime_deseni(tk.haric)

    satirlar, sonuc.eksik = t.takip_listesi(alt, tk.liste_sayfasi)
    sonuc.ad = t.ad
    if sonuc.eksik:
        log.warning("%s: %d liste sayfasında bitmedi; daha eski hareketler okunamadı. Takibi daha sık taratın "
                    "(Otomatik takip sayfasından sıklık seçin).", t.ad, tk.liste_sayfasi)
    en_yeni, hatali = imlec, []
    tek = getattr(t, "tek_konu", None)
    for a in satirlar:
        k = konular.get(a.id)
        sinir = k["s"] if k and k.get("s") else alt
        if a.son_mesaj and a.son_mesaj <= sinir:
            continue                                   # listeye göre bu konuda yeni bir şey yok
        try:
            en_yeni = max(en_yeni, a.son_mesaj)
            if tek:
                # Tek konu izleniyor (konu adresi verildi): başlangıç noktasından sonraki her yorum; kelime
                # yazıldıysa ('*' değilse) yalnız kelimenin geçtiği yorumlar
                yeni = _yeni_mesajlar(t, a, sinir, gorulen)
                for m in yeni:
                    gorulen[m.id] = m.tarih
                hepsi = all(q.strip() == "*" for q in tk.sorgular)
                uyan = [m for m in yeni if not _gecersiz(m) and (hepsi or filtre.metin_eslesir(m.metin, tk.sorgular))
                        and not (haric and haric.search(m.metin))]
                if uyan:
                    sonuc.kayitlar.append(Kayit("takip", _forum_kabuk(a, uyan)))
                konular[a.id] = {"d": "tek", "s": max([m.tarih for m in yeni] + [sinir, a.son_mesaj]), "t": simdi}
                continue
            durum = k["d"] if k else None
            if durum is None and filtre.baslik_puani(a.baslik, tk.sorgular, tk.forum_kelimeleri):
                if haric and haric.search(f"{a.baslik}\n{a.metin}"):
                    konular[a.id] = {"d": "haric", "s": a.son_mesaj, "t": simdi}
                    continue
                acilis = a.tarih
                if not acilis:                         # DonanımHaber listesinde açılış zamanı yok: ilk sayfadan
                    ilk = t.sayfa_mesajlari(a, 1)
                    acilis = ilk[0].tarih if ilk else 0
                durum = "izleniyor" if acilis > max(alt, taban) else "eski"
                konular[a.id] = {"d": durum, "s": 0, "t": acilis if durum == "izleniyor" else simdi}
                k = konular[a.id]

            if durum == "izleniyor":
                if tk.min_yorum and 0 <= a.yorum < tk.min_yorum:
                    k["s"] = a.son_mesaj
                    continue
                konu = t.konu_cek(a)
                if haric and haric.search(f"{konu.baslik}\n{konu.metin}"):   # listede yalnız başlık görünüyordu
                    konular[a.id] = {"d": "haric", "s": a.son_mesaj, "t": simdi}
                    continue
                mesajlar = [konu] + [y for _, y in tum_yorumlar(konu.yorumlar)]
                for _, y in tum_yorumlar(konu.yorumlar):
                    gorulen[y.id] = y.tarih
                konular[a.id] = {"d": "raporlandi", "s": max((m.tarih for m in mesajlar), default=a.son_mesaj),
                                 "t": simdi}
                sonuc.kayitlar.append(Kayit("yeni", konu))
            elif durum == "raporlandi":
                yeni = _yeni_mesajlar(t, a, sinir, gorulen)
                for m in yeni:
                    gorulen[m.id] = m.tarih
                yeni = [m for m in yeni if not _gecersiz(m)]
                if yeni:
                    sonuc.kayitlar.append(Kayit("takip", _forum_kabuk(a, yeni)))
                    k["t"] = simdi
                k["s"] = max([m.tarih for m in yeni] + [k.get("s", 0), a.son_mesaj])
            elif durum != "haric":                     # eski ya da başlığı uymayan konu: yalnızca kelime geçen yorumlar
                yeni = _yeni_mesajlar(t, a, sinir, gorulen)
                for m in yeni:
                    gorulen[m.id] = m.tarih
                uyan = [m for m in yeni if not _gecersiz(m) and filtre.metin_eslesir(m.metin, tk.sorgular)
                        and not (haric and haric.search(m.metin))]
                if uyan:
                    sonuc.kayitlar.append(Kayit("kelime", _forum_kabuk(a, uyan)))
                konular[a.id] = {"d": durum or "diger", "s": max([m.tarih for m in yeni] + [a.son_mesaj]),
                                 "t": simdi}
        except EngelHatasi:
            raise
        except Exception as e:  # noqa: BLE001 — tek konu (silinmiş, taşınmış) taramayı durdurmasın
            log.warning("%s: konu okunamadı, sonraki taramada tekrar denenecek (%s): %s", t.ad, a.url, e)
            hatali.append(a.son_mesaj)

    # İmleç: okunamayan konunun hareketi bir sonraki taramanın penceresinde kalsın
    yeni_imlec = min(en_yeni, simdi)
    if hatali:
        yeni_imlec = max(imlec, min(yeni_imlec, min(hatali) - 1))
    d["son_tarama"] = simdi
    d["imlec"] = yeni_imlec
    taban = yeni_imlec - FORUM_ORTUSME - 3600
    d["gorulen"] = {i: ts for i, ts in gorulen.items() if ts >= taban}
    d["konular"] = {i: k for i, k in konular.items()
                    if k["d"] == "tek"
                    or (k["d"] == "diger" and k.get("s", 0) >= taban)
                    or (k["d"] == "izleniyor" and simdi - k["t"] < IZLEME_OMRU)
                    or (k["d"] in ("raporlandi", "eski", "haric") and simdi - k["t"] < KONU_OMRU)}


def _forum_kabuk(a: Aday, yorumlar: list[Yorum]) -> Konu:
    return Konu(kaynak=a.kaynak, kaynak_ad=a.kaynak_ad, id=a.id, baslik=a.baslik, url=a.url, yazar="",
                tarih=a.tarih, puan=0, yorum_sayisi=max(a.yorum, 0), metin="",
                yorumlar=sorted(yorumlar, key=lambda y: y.tarih))


# ---- çalıştırma --------------------------------------------------------------
def _anahtarlar(tk: Takip) -> list[str]:
    """toplayicilar() ile aynı sırada: önce subreddit'ler, sonra forumlar, sonra Hacker News."""
    return ([f"reddit:{s.lower()}" for s in tk.reddit] + [f"forum:{u.rstrip('/')}" for u in tk.forumlar]
            + (["hackernews"] if tk.hackernews else []))


# ---- Hacker News ---------------------------------------------------------------
HN_ORTUSME = 1800             # arama servisi yeni kayıtları birkaç dakika gecikmeyle dizinler
HN_SAYFA_TAVANI = 10          # arama servisi tek sorguda en fazla 10 × 100 kayıt veriyor
HN_PENCERE_TAVANI = 5         # dolarsa en eski kaydın altından yeni pencere: bir taramada en fazla ~5000 kayıt
HN_KONU_TAVANI = 200          # yeni yorumları izlenen / yorum sayısı beklenen en fazla konu


def _hn_ara(t, etiket: str, sorgu: str, since: int) -> tuple[list[dict], bool]:
    """since'ten sonraki kayıtlar. Sonuçlar en yeniden eskiye gelir: 1000 kayıtta kesilirse kalan EN ESKİ kısımdır
    ve imleç ilerleyince bir daha alınamaz → aynı taramada en eski kaydın altından devam edilir. Pencere sınırında
    tekrar gelen kayıtlar çağıran tarafta id ile elenir. İkinci değer: tavana takıldı (bir kısmı alınamadı)."""
    hits, ust = [], None
    for _ in range(HN_PENCERE_TAVANI):
        numerik = f"created_at_i>{since}" + (f",created_at_i<={ust}" if ust else "")
        pencere: list[dict] = []
        for sayfa in range(HN_SAYFA_TAVANI):
            j = t.ara(sorgu, "search_by_date", etiket, numerik, sayfa, sure=None)
            pencere += j.get("hits") or []
            if sayfa + 1 >= int(j.get("nbPages") or 0):
                break
        hits += pencere
        if not pencere or int(j.get("nbHits") or 0) <= len(pencere):
            return hits, False
        ust = min(int(h.get("created_at_i") or 0) for h in pencere)
    return hits, True


def _hn_kabuk(kid: str, bilgi: dict, yorumlar: list[Yorum]) -> Konu:
    from .hackernews import AD, konu_adresi
    return Konu(kaynak="hackernews", kaynak_ad=AD, id=kid, baslik=bilgi.get("baslik") or f"Konu {kid}",
                url=konu_adresi(kid), yazar="", tarih=bilgi.get("tarih", 0), puan=0, yorum_sayisi=0, metin="",
                yorumlar=sorted(yorumlar, key=lambda y: y.tarih))


def hn_tara(t, tk: Takip, d: dict, simdi: int, sonuc: KaynakSonucu) -> None:
    from .hackernews import _metin, konu_olustur, yorum_agaci
    sonuc.ilk = "imlec" not in d
    taban = d.setdefault("baslangic", tk.baslangic)
    since = taban if sonuc.ilk else d["imlec"] - HN_ORTUSME
    sonuc.bas = d.get("son_tarama", taban)
    gorulen: dict = d.setdefault("gorulen", {})
    konular: dict = d.setdefault("konular", {})
    haric = kelime_deseni(tk.haric)
    eksik = False

    def yorum(c: dict) -> Yorum:
        return Yorum(id=str(c["objectID"]), yazar=c.get("author") or "", tarih=int(c.get("created_at_i") or 0),
                     puan=int(c.get("points") or 0), metin=_metin(c.get("comment_text")))

    # 1) Kelimeye uyan yeni konular
    for q in tk.sorgular:
        hits, dolu = _hn_ara(t, "story", q, since)
        eksik |= dolu
        for h in hits:
            kid, ts = str(h["objectID"]), int(h.get("created_at_i") or 0)
            if kid in gorulen or kid in konular or ts <= taban:
                continue
            gorulen[kid] = ts
            metin = f"{h.get('title') or ''}\n{_metin(h.get('story_text'))}"
            if haric and haric.search(metin):
                konular[kid] = {"d": "haric", "t": ts}
            elif filtre.alakali(h.get("title") or "", _metin(h.get("story_text")), tk.sorgular):
                konular[kid] = {"d": "izleniyor", "n": int(h.get("num_comments") or 0), "t": ts}

    # 2) Takipteki (dosyaya girmiş) konulara gelen yeni yorumlar
    takip_yorum: dict[str, list[Yorum]] = defaultdict(list)
    bilgi: dict[str, dict] = {}
    raporlanan = sorted((k for k, v in konular.items() if v["d"] == "raporlandi"), key=lambda k: -konular[k]["t"])
    for kid in raporlanan[:HN_KONU_TAVANI]:
        hits, dolu = _hn_ara(t, f"comment,story_{kid}", "", since)
        eksik |= dolu
        for c in hits:
            cid, ts = str(c["objectID"]), int(c.get("created_at_i") or 0)
            if cid in gorulen or ts <= taban:
                continue
            gorulen[cid] = ts
            y = yorum(c)
            if not _gecersiz(y) and not (haric and haric.search(y.metin)):
                takip_yorum[kid].append(y)
                bilgi[kid] = {"baslik": c.get("story_title"), "tarih": 0}
                konular[kid]["t"] = ts

    # 3) Başka konularda kelime geçen yeni yorumlar
    kelime_yorum: dict[str, list[Yorum]] = defaultdict(list)
    for q in tk.sorgular:
        hits, dolu = _hn_ara(t, "comment", q, since)
        eksik |= dolu
        for c in hits:
            cid, ts = str(c["objectID"]), int(c.get("created_at_i") or 0)
            kid = str(c.get("story_id") or "")
            if cid in gorulen or ts <= taban or not kid:
                continue
            gorulen[cid] = ts
            k = konular.get(kid)
            if k and k["d"] in ("raporlandi", "haric"):
                continue
            y = yorum(c)
            if _gecersiz(y) or not filtre.metin_eslesir(y.metin, tk.sorgular) or (haric and haric.search(y.metin)):
                continue
            if k and k["d"] == "izleniyor":
                continue                     # konu yorum sayısına ulaşınca tüm yorumlarıyla gelecek
            kelime_yorum[kid].append(y)
            bilgi[kid] = {"baslik": c.get("story_title"), "tarih": 0}

    # 4) Yorum sayısına ulaşan (ya da min_yorum = 0) konular tüm yorumlarıyla
    izlenen = sorted((k for k, v in konular.items() if v["d"] == "izleniyor"), key=lambda k: -konular[k]["t"])
    for kid in izlenen[:HN_KONU_TAVANI]:
        if tk.min_yorum and konular[kid].get("n", 0) < tk.min_yorum:
            j = t.ara("", "search", f"story,story_{kid}", "", 0, sure=None)
            h = (j.get("hits") or [{}])[0]
            konular[kid]["n"] = int(h.get("num_comments") or 0)
            if konular[kid]["n"] < tk.min_yorum:
                continue
        veri = t.ag.get_json(f"https://hn.algolia.com/api/v1/items/{kid}")
        konu = konu_olustur(veri, yorum_agaci(veri.get("children")))
        for _, y in tum_yorumlar(konu.yorumlar):
            gorulen[y.id] = y.tarih
        konu.yorum_sayisi = max(konu.yorum_sayisi, sum(1 for _ in tum_yorumlar(konu.yorumlar)))
        konular[kid] = {"d": "raporlandi", "t": simdi}
        takip_yorum.pop(kid, None)
        kelime_yorum.pop(kid, None)
        sonuc.kayitlar.append(Kayit("yeni", konu))
    for kid, ys in takip_yorum.items():
        sonuc.kayitlar.append(Kayit("takip", _hn_kabuk(kid, bilgi.get(kid, {}), ys)))
    for kid, ys in kelime_yorum.items():
        sonuc.kayitlar.append(Kayit("kelime", _hn_kabuk(kid, bilgi.get(kid, {}), ys)))

    d["son_tarama"] = simdi
    d["imlec"] = simdi
    sonuc.eksik = eksik
    alt = simdi - HN_ORTUSME - 6 * 3600
    d["gorulen"] = {i: ts for i, ts in gorulen.items() if ts >= alt}
    d["konular"] = {i: k for i, k in konular.items()
                    if simdi - k["t"] < (IZLEME_OMRU if k["d"] == "izleniyor" else KONU_OMRU)}


def takip_calistir(tk: Takip, ay: Ayarlar) -> tuple[Path | None, bool]:
    """Bir takibin taramasını yapar. (yeni içerik varsa yazılan .md dosyası yoksa None,
    erişilemeyen kaynak oldu mu)."""
    log.info("════ Takip: %s ════", tk.ad)
    log.info("Kelimeler: %s | Kaynaklar: %s", " · ".join(tk.sorgular), tk.ozet())
    yol = durum_yolu(tk, ay)
    try:
        kilit = Kilit(yol.with_suffix(".kilit")).__enter__()
    except TakipMesgul:
        log.warning("'%s' takibi şu anda başka bir pencerede ya da otomatik görevde çalışıyor; bu tarama atlandı.",
                    tk.ad)
        return None, False
    try:
        durum = durum_yukle(yol)
        simdi = int(time.time())
        ist = Istemciler(ay)
        topl = toplayicilar(tk, ist)
        for i in ist._hepsi.values():
            i.taze = True
        sonuclar, yeni_durum = [], {}
        for anahtar, t in zip(_anahtarlar(tk), topl):
            s = KaynakSonucu(ad=t.ad, tur=t.tur, adres=getattr(t, "adres", ""))
            d = copy.deepcopy(durum["kaynaklar"].get(anahtar, {}))
            bas = time.monotonic()
            try:
                {"reddit": reddit_tara, "hackernews": hn_tara}.get(t.tur, forum_tara)(t, tk, d, simdi, s)
                yeni_durum[anahtar] = d
                log.info("%s: %s → %d yeni konu, %d takipteki konuya yeni yorum, %d kelime geçen yorum%s",
                         t.ad, "başlangıç noktası kondu" if s.ilk else "son taramadan bu yana",
                         sum(k.tur == "yeni" for k in s.kayitlar),
                         sum(len(k.konu.yorumlar) for k in s.kayitlar if k.tur == "takip"),
                         sum(len(k.konu.yorumlar) for k in s.kayitlar if k.tur == "kelime"),
                         "" if not s.eksik else " (devamı sonraki taramada)" if t.tur == "reddit"
                         else " (liste sınırına ulaşıldı; daha eski hareketler okunamadı)")
            except Exception as e:  # noqa: BLE001 — bir kaynak çökerse diğerleri yine taranır
                from .xenforo import BicimHatasi
                if isinstance(e, FileNotFoundError):     # kullanıcının adresiyle ilgili: hata dökümü gerekmez
                    e = RuntimeError(f"{e} sayfası bulunamadı (silinmiş ya da adres yanlış yazılmış olabilir)")
                    log.error("%s erişilemedi: %s", t.ad, e)
                elif isinstance(e, (EngelHatasi, MesgulHatasi, BicimHatasi)):
                    log.error("%s erişilemedi: %s", t.ad, e)
                else:
                    log.exception("%s taranırken hata", t.ad)
                s.durum, s.hata, s.kayitlar = "erisilemedi", str(e) or type(e).__name__, []
            s.istek, s.sure_sn = t.istek_sayisi(), round(time.monotonic() - bas)
            sonuclar.append(s)

        dosya = None
        if any(s.kayitlar for s in sonuclar):
            dosya = cikti_takip.dosya_yaz(tk, ay, sonuclar, datetime.fromtimestamp(simdi))
            log.info("Takip dosyası: %s", dosya)
        else:
            log.info("'%s': son taramadan bu yana yeni içerik yok; dosya yazılmadı.", tk.ad)
        durum["kaynaklar"].update(yeni_durum)
        if any(s.durum != "erisilemedi" for s in sonuclar):   # hiçbir kaynağa ulaşılamadıysa "tarandı" denmez
            durum["son_tarama"] = simdi
        durum_kaydet(yol, durum)
        return dosya, any(s.durum == "erisilemedi" for s in sonuclar)
    finally:
        kilit.__exit__()

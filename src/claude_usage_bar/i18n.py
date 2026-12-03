"""User-facing strings in English, with a Turkish catalogue on top.

No Qt here on purpose: `core.models` formats durations for the UI and must stay
importable without a QApplication, so Qt's own `tr()` machinery is out. The
catalogue is small enough that a dict beats a .ts/.qm build step.

English is the source language and doubles as the key, gettext style. A missing
translation therefore falls back to readable English rather than to a key like
`tray.menu.refresh`, and adding a string needs no catalogue edit until someone
wants it translated.

Language is process-global. The bar is a single-user desktop app with one
window; threading a locale through every painter would buy nothing.
"""

from __future__ import annotations

import logging

log = logging.getLogger(__name__)

DEFAULT_LANGUAGE = "en"

#: Code -> the name shown in the settings dropdown, in that language itself.
LANGUAGES = {"en": "English", "tr": "Türkçe"}

#: A handful of strings have no readable English source to key on - a bare "d"
#: would be a poor dictionary key - so they get symbolic keys and an English
#: catalogue of their own. Everything else keys on its English source directly.
_ENGLISH = {
    "unit.day": "d",
    "unit.hour": "h",
    "unit.minute": "m",
}

#: English source string -> Turkish. Anything absent stays English.
_TURKISH = {
    # -- durations and ages ------------------------------------------------
    "soon": "birazdan",
    "just now": "az önce",
    "{n}s ago": "{n} sn önce",
    "{n}m ago": "{n} dk önce",
    "{n}h ago": "{n} sa önce",
    "{n}d ago": "{n} gün önce",
    # Single-letter duration units, e.g. "3d 8h" -> "3g 8s".
    "unit.day": "g",
    "unit.hour": "s",
    "unit.minute": "dk",
    "Mon": "Pzt",
    "Tue": "Sal",
    "Wed": "Çar",
    "Thu": "Per",
    "Fri": "Cum",
    "Sat": "Cmt",
    "Sun": "Paz",
    # -- limit windows -----------------------------------------------------
    "5-hour session": "5 saatlik oturum",
    "Weekly limit": "Haftalık limit",
    "Weekly": "Haftalık",
    "overall": "kapsamlı",
    "Apps": "Uygulamalar",
    "no reset info": "sıfırlanma bilgisi yok",
    "resets: {when}": "sıfırlanma: {when}",
    "waiting for data": "veri bekleniyor",
    "updated {age}": "güncellendi: {age}",
    # -- connection states -------------------------------------------------
    "no connection - previous values": "bağlantı yok - eski değerler",
    "no connection - last known values": "bağlantı yok - son bilinen değerler",
    "offline": "çevrimdışı",
    "offline - last known values": "çevrimdışı - son bilinen değerler",
    "session waiting to be renewed": "oturum tazelenmeyi bekliyor",
    "sign in with Claude Code": "Claude Code'da oturum açın",
    # -- tray menu ---------------------------------------------------------
    "Refresh now": "Şimdi yenile",
    "Minimise to tray": "Tray'e indir",
    "Show bar": "Barı göster",
    "View": "Görünüm",
    "Embedded": "Gömülü",
    "Floating": "Yüzen",
    "Width": "Genişlik",
    "Narrow": "Dar",
    "Normal": "Normal",
    "Wide": "Geniş",
    "Settings…": "Ayarlar…",
    "Settings": "Ayarlar",
    "Start with Windows": "Windows açılışında başlat",
    "Quit": "Çıkış",
    # -- detail panel ------------------------------------------------------
    "Claude usage": "Claude kullanımı",
    "5-hour": "5 saatlik",
    # -- notifications -----------------------------------------------------
    "Usage {percent}. Resets: {when}": "Kullanım {percent}. Sıfırlanma: {when}",
    # -- settings dialog ---------------------------------------------------
    "Claude Usage Bar - Settings": "Claude Usage Bar - Ayarlar",
    "Appearance": "Görünüm",
    "Language": "Dil",
    "Placement": "Yerleşim",
    "Embedded in the taskbar": "Taskbar'a gömülü",
    "Floating above the taskbar": "Taskbar üstünde yüzen",
    "Colour theme": "Renk teması",
    "Semantic (green/amber/red)": "Anlamsal (yeşil/amber/kırmızı)",
    "Claude coral": "Claude mercanı",
    "Bar background": "Bar arka planı",
    "Same as taskbar (invisible)": "Taskbar ile aynı (görünmez)",
    "Slightly raised panel": "Hafif kabartılmış panel",
    "Sunken / dark": "Gömük / koyu zemin",
    "or #1F1F1F": "veya #1F1F1F",
    "Bar width (px)": "Bar genişliği (px)",
    "Right margin (px)": "Sağ boşluk (px)",
    "Show the 5-hour percentage": "5 saatlik yüzdeyi göster",
    "Show the weekly percentage too": "Haftalık yüzdeyi de göster",
    "Data": "Veri",
    "Refresh interval": "Güncelleme aralığı",
    " s": " sn",
    "Notifications": "Bildirimler",
    "Threshold notifications on": "Eşik bildirimleri açık",
    "Thresholds (%)": "Eşikler (%)",
    "Account and startup": "Hesap ve başlangıç",
    "Read-only mode (never renew the token)": "Salt-okunur mod (token'ı hiç yenileme)",
    (
        "While this is on the app never renews the token. If it expires\n"
        "with Claude Code closed, the bar waits until you open Claude Code."
    ): (
        "Açıkken uygulama token'ı hiç yenilemez. Claude Code kapalıyken\n"
        "token süresi dolarsa bar, siz Claude Code'u açana kadar bekler."
    ),
    "Changing the language takes effect immediately.": "Dil değişikliği anında uygulanır.",
    # -- accounts ----------------------------------------------------------
    "Account": "Hesap",
    "Accounts…": "Hesaplar…",
    "All accounts": "Tüm hesaplar",
    "Active account (Claude Code)": "Aktif hesap (Claude Code)",
    "Claude Usage Bar - Accounts": "Claude Usage Bar - Hesaplar",
    "Active in Claude Code": "Claude Code'da aktif",
    "On the bar": "Çubukta",
    "Show on bar": "Çubukta göster",
    "Make active": "Aktif yap",
    "Remove": "Kaldır",
    "Close": "Kapat",
    "loading…": "yükleniyor…",
    (
        "Accounts are added when you run `claude /login` in a terminal.\n"
        "Making an account active signs the terminal Claude Code in with it."
    ): (
        "Hesaplar, terminalde `claude /login` yaptığında eklenir.\n"
        "Bir hesabı aktif yapmak terminaldeki Claude Code'u o hesaba geçirir."
    ),
    "No saved accounts yet. Run `claude /login` once.": (
        "Henüz kayıtlı hesap yok. Bir kez `claude /login` çalıştır."
    ),
    "Switching account": "Hesap değiştiriliyor",
    (
        "{n} Claude Code session(s) are open in a terminal. They keep using the\n"
        "old account until they are restarted."
    ): (
        "Terminalde açık {n} Claude Code oturumu var. Bunlar yeniden\n"
        "başlatılana kadar eski hesabı kullanmaya devam eder."
    ),
    "Switch now": "Şimdi geç",
    "Close sessions and switch": "Oturumları kapat ve geç",
    "Switch when they end": "Oturumlar bitince geç",
    "Cancel": "Vazgeç",
    "Waiting for terminal sessions to end, then switching to {email}.": (
        "Terminal oturumlarının bitmesi bekleniyor, sonra {email} hesabına geçilecek."
    ),
    "Cancel pending switch": "Bekleyen geçişi iptal et",
    "Claude Code is now signed in as {email}.": "Claude Code artık {email} hesabında.",
    "Could not switch account: {error}": "Hesap değiştirilemedi: {error}",
    "Remove {email} from the bar?": "{email} çubuktan kaldırılsın mı?",
}

_CATALOGUES = {"en": _ENGLISH, "tr": _TURKISH}
_current = DEFAULT_LANGUAGE


def set_language(code: str) -> str:
    """Switch the active language. Unknown codes fall back to English."""
    global _current
    if code not in LANGUAGES:
        log.warning("unknown language %r, falling back to %s", code, DEFAULT_LANGUAGE)
        code = DEFAULT_LANGUAGE
    _current = code
    return _current


def language() -> str:
    return _current


def t(text: str, **kwargs: object) -> str:
    """Translate `text`, then substitute any `{placeholders}`.

    Formatting happens after the lookup so a translation is free to move its
    placeholders around - Turkish puts the unit after the number where English
    puts it before.
    """
    catalogue = _CATALOGUES.get(_current, {})
    if text in catalogue:
        translated = catalogue[text]
    elif text in _ENGLISH:
        translated = _ENGLISH[text]  # a symbolic key with no entry for this language
    else:
        translated = text  # untranslated: the source is already English
    if not kwargs:
        return translated
    try:
        return translated.format(**kwargs)
    except (KeyError, IndexError):
        # A catalogue entry with the wrong placeholders must not take the app
        # down; the English source is always correct by construction.
        log.warning("bad placeholders in translation of %r", text)
        return _ENGLISH.get(text, text).format(**kwargs)


def percent(value: float) -> str:
    """Percentages sit on opposite sides of the number in the two languages."""
    return f"%{value:.0f}" if _current == "tr" else f"{value:.0f}%"

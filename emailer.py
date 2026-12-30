"""Builds and sends the daily price email."""
from __future__ import annotations

import smtplib
import ssl
from datetime import datetime
from email.message import EmailMessage
from email.utils import formataddr, make_msgid
from html import escape
from typing import Optional, Tuple

from analysis import CHEAP, EXPENSIVE, DayAnalysis, format_ranges
from storage import Settings, Subscriber

WEEKDAYS = {
    "fi": ["maanantai", "tiistai", "keskiviikko", "torstai", "perjantai", "lauantai", "sunnuntai"],
    "en": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
}

T = {
    "fi": {
        "subject": "Pörssisähkö {date}: halvin {cheap} c/kWh klo {hour}",
        "hello": "Hei {name},",
        "intro": "tässä pörssisähkön hinnat ja suositukset kulutuksen ajoitukseen.",
        "today": "Tänään", "tomorrow": "Huomenna",
        "avg": "Keskihinta", "min": "Halvin", "max": "Kallein",
        "use": "Keskitä kulutus", "avoid": "Vältä kulutusta",
        "window": "Paras {n} tunnin jakso",
        "window_tip": "esim. pyykit, astianpesu, sähköauton lataus, sauna",
        "save": "Ajoittamalla kulutuksen parhaaseen jaksoon säästät noin {d} c/kWh kalleimpaan jaksoon verrattuna.",
        "flat": "Hinnat ovat tasaiset koko päivän – ajoituksella ei ole juuri merkitystä.",
        "negative": "Huom: sähkön hinta on negatiivinen klo {r}!",
        "missing": "Huomisen hinnat eivät olleet vielä saatavilla (julkaistaan yleensä noin klo 14.15).",
        "hour": "Tunti", "price": "Hinta", "rating": "Arvio",
        "r_cheap": "Halpa ✓", "r_normal": "", "r_expensive": "Kallis ✗",
        "footer": "Hinnat sisältävät ALV:n 25,5 %. Tunnin hinta on varttihintojen keskiarvo. Lähde: {src}.",
        "unsub": "Et halua näitä viestejä? Vastaa tähän viestiin, niin poistamme sinut listalta.",
        "c": "c/kWh",
    },
    "en": {
        "subject": "Spot electricity {date}: cheapest {cheap} c/kWh at {hour}",
        "hello": "Hi {name},",
        "intro": "here are today's and tomorrow's spot electricity prices with tips on when to use power.",
        "today": "Today", "tomorrow": "Tomorrow",
        "avg": "Average", "min": "Lowest", "max": "Highest",
        "use": "Focus consumption on", "avoid": "Avoid consumption at",
        "window": "Best {n}-hour block",
        "window_tip": "e.g. laundry, dishwasher, EV charging, sauna",
        "save": "Shifting usage to the best block saves about {d} c/kWh compared to the priciest block.",
        "flat": "Prices are flat all day – timing makes little difference.",
        "negative": "Note: the price is negative at {r}!",
        "missing": "Tomorrow's prices were not available yet (usually published around 14:15).",
        "hour": "Hour", "price": "Price", "rating": "Rating",
        "r_cheap": "Cheap ✓", "r_normal": "", "r_expensive": "Pricey ✗",
        "footer": "Prices include 25.5% VAT. Hourly price is the average of 15-minute prices. Source: {src}.",
        "unsub": "Don't want these emails? Reply to this message and we'll remove you.",
        "c": "c/kWh",
    },
}

COLORS = {CHEAP: "#d6f5dd", EXPENSIVE: "#fbd9d6", "normal": "#ffffff"}
TEXT_COLORS = {CHEAP: "#11612a", EXPENSIVE: "#9b1c13", "normal": "#333333"}


def fmt(v: float, lang: str) -> str:
    s = f"{v:.2f}"
    return s.replace(".", ",") if lang == "fi" else s


def day_title(a: DayAnalysis, label: str, lang: str) -> str:
    wd = WEEKDAYS[lang][a.day.weekday()]
    return f"{label} – {wd} {a.day.day}.{a.day.month}." if lang == "fi" else f"{label} – {wd} {a.day:%d %b}"


def build_email(sub: Subscriber, today: DayAnalysis, tomorrow: Optional[DayAnalysis],
                source: str) -> Tuple[str, str, str]:
    """Return (subject, plain text, html)."""
    lang = sub.language if sub.language in T else "fi"
    t = T[lang]
    days = [(t["today"], today)]
    if sub.include_tomorrow:
        days.append((t["tomorrow"], tomorrow))

    # Subject highlights the most relevant upcoming day (tomorrow if known).
    focus = tomorrow if (sub.include_tomorrow and tomorrow and tomorrow.available) else today
    if focus and focus.available:
        h, p = min(focus.hours, key=lambda hp: hp[1])
        date_s = f"{focus.day.day}.{focus.day.month}." if lang == "fi" else f"{focus.day:%d %b}"
        subject = t["subject"].format(date=date_s, cheap=fmt(p, lang), hour=f"{h.hour:02d}")
    else:
        subject = "Pörssisähkö" if lang == "fi" else "Spot electricity"

    text = [t["hello"].format(name=sub.name), t["intro"], ""]
    html = [
        '<div style="font-family:Segoe UI,Helvetica,Arial,sans-serif;max-width:640px;'
        'margin:auto;color:#222;font-size:15px;line-height:1.45">',
        f"<p>{escape(t['hello'].format(name=sub.name))}<br>{escape(t['intro'])}</p>",
    ]

    for label, a in days:
        if not a or not a.available:
            text += [label.upper(), t["missing"], ""]
            html.append(f"<h2 style='margin:24px 0 6px;font-size:19px'>{escape(label)}</h2>"
                        f"<p style='color:#666'>{escape(t['missing'])}</p>")
            continue
        title = day_title(a, label, lang)
        text += _text_day(a, title, t, lang)
        html.append(_html_day(a, title, t, lang))

    footer = t["footer"].format(src=source)
    text += ["", footer, t["unsub"]]
    html.append(f"<p style='color:#888;font-size:12px;margin-top:28px'>{escape(footer)}<br>"
                f"{escape(t['unsub'])}</p></div>")
    return subject, "\n".join(text), "\n".join(html)


def _advice(a: DayAnalysis, t: dict, lang: str):
    cheap = [h for h, r in a.rating.items() if r == CHEAP]
    pricey = [h for h, r in a.rating.items() if r == EXPENSIVE]
    lines = []
    if a.flat:
        lines.append(("info", t["flat"]))
    if cheap:
        lines.append(("good", f"{t['use']}: {format_ranges(cheap)}"))
    if pricey:
        lines.append(("bad", f"{t['avoid']}: {format_ranges(pricey)}"))
    if a.best_window:
        w = a.best_window
        lines.append(("good", f"{t['window'].format(n=w.hours)}: {w.start.hour:02d}–{w.end_hour:02d} "
                              f"({fmt(w.avg, lang)} {t['c']}) – {t['window_tip']}"))
        if not a.flat and a.savings_vs_worst >= 0.5:
            lines.append(("info", t["save"].format(d=fmt(a.savings_vs_worst, lang))))
    if a.negative_hours:
        lines.append(("good", t["negative"].format(r=format_ranges(a.negative_hours))))
    return lines


def _text_day(a: DayAnalysis, title: str, t: dict, lang: str):
    out = [title.upper(),
           f"{t['avg']} {fmt(a.avg, lang)} | {t['min']} {fmt(a.min, lang)} | "
           f"{t['max']} {fmt(a.max, lang)} {t['c']}"]
    out += [f"  • {line}" for _, line in _advice(a, t, lang)]
    out.append("")
    for h, p in a.hours:
        r = a.rating.get(h, "normal")
        mark = {CHEAP: "  <-- " + t["r_cheap"], EXPENSIVE: "  <-- " + t["r_expensive"]}.get(r, "")
        out.append(f"  {h.hour:02d}–{(h.hour + 1) % 24:02d}  {fmt(p, lang):>6} {t['c']}{mark}")
    out.append("")
    return out


def _html_day(a: DayAnalysis, title: str, t: dict, lang: str) -> str:
    icon = {"good": "🟢", "bad": "🔴", "info": "ℹ️"}
    advice = "".join(f"<li style='margin:3px 0'>{icon[k]} {escape(s)}</li>" for k, s in _advice(a, t, lang))
    stats = (f"<table style='border-collapse:collapse;margin:6px 0 10px'><tr>"
             + "".join(
                 f"<td style='padding:6px 14px 6px 0'><div style='color:#777;font-size:12px'>{escape(lbl)}</div>"
                 f"<div style='font-size:18px;font-weight:600'>{fmt(v, lang)}"
                 f"<span style='font-size:12px;font-weight:400'> {t['c']}</span></div></td>"
                 for lbl, v in ((t["avg"], a.avg), (t["min"], a.min), (t["max"], a.max)))
             + "</tr></table>")

    span = max(a.max - min(a.min, 0), 0.01)
    rows = []
    for h, p in a.hours:
        r = a.rating.get(h, "normal")
        width = max(2, int(100 * (p - min(a.min, 0)) / span))
        bar_color = {CHEAP: "#2e9e4f", EXPENSIVE: "#d0443a"}.get(r, "#9aa5b1")
        rows.append(
            f"<tr style='background:{COLORS[r]};color:{TEXT_COLORS[r]}'>"
            f"<td style='padding:3px 8px;white-space:nowrap'>{h.hour:02d}–{(h.hour + 1) % 24:02d}</td>"
            f"<td style='padding:3px 8px;text-align:right;white-space:nowrap'>{fmt(p, lang)}</td>"
            f"<td style='padding:3px 8px;width:55%'><div style='background:{bar_color};height:10px;"
            f"width:{width}%;border-radius:2px'></div></td>"
            f"<td style='padding:3px 8px;white-space:nowrap;font-size:13px'>{escape(t['r_' + r])}</td></tr>")
    table = ("<table style='border-collapse:collapse;width:100%;font-size:14px'>"
             f"<tr style='color:#777;font-size:12px;text-align:left'><th style='padding:3px 8px'>{t['hour']}</th>"
             f"<th style='padding:3px 8px;text-align:right'>{t['c']}</th><th></th><th></th></tr>"
             + "".join(rows) + "</table>")
    return (f"<h2 style='margin:26px 0 4px;font-size:19px'>{escape(title)}</h2>{stats}"
            f"<ul style='padding-left:4px;list-style:none;margin:0 0 12px'>{advice}</ul>{table}")


def send_email(settings: Settings, to_addr: str, to_name: str, subject: str,
               text: str, html: str) -> None:
    msg = EmailMessage()
    sender = settings.from_address or settings.smtp_user
    msg["From"] = formataddr((settings.from_name, sender))
    msg["To"] = formataddr((to_name, to_addr))
    msg["Subject"] = subject
    msg["Message-ID"] = make_msgid(domain=sender.split("@")[-1] if "@" in sender else None)
    msg.set_content(text)
    msg.add_alternative(html, subtype="html")

    ctx = ssl.create_default_context()
    if settings.smtp_security == "ssl":
        server = smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, context=ctx, timeout=30)
    else:
        server = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=30)
    with server:
        if settings.smtp_security == "starttls":
            server.starttls(context=ctx)
        if settings.smtp_user:
            server.login(settings.smtp_user, settings.password)
        server.send_message(msg)

"""Pörssisähkö-apuri – desktop app for daily spot-price emails.

Run the GUI:            python main.py
Send now (no GUI):      python main.py --send-now      (for Task Scheduler / cron)
Show prices in console: python main.py --prices
Write email previews:   python main.py --preview
Save raw site HTML:     python main.py --dump-page page.html
"""
from __future__ import annotations

import argparse
import logging
import os
import queue
import subprocess
import sys
import threading
import webbrowser
from datetime import datetime
from pathlib import Path

import shortcuts
from analysis import CHEAP, EXPENSIVE, analyze_day, format_ranges
from prices import HELSINKI, SOURCES, dump_raw_page
from service import (DailyScheduler, PriceSnapshot, get_snapshot, render_for, run_scheduled,
                     run_daily_job, send_to)
from storage import (DATA_DIR, SUBSCRIBERS_FILE, Settings, Subscriber,
                     SubscriberStore, load_state, save_state)

log = logging.getLogger("porssi")


def open_path(path: str) -> None:
    """Open a file or folder with the OS default application."""
    if sys.platform.startswith("win"):
        os.startfile(path)  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])


def write_preview(sub: Subscriber, snap: PriceSnapshot) -> str:
    subject, _text, html = render_for(sub, snap)
    path = os.path.join(DATA_DIR, f"preview_{sub.id}.html")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(f"<!doctype html><meta charset='utf-8'><title>{subject}</title>"
                 f"<p style='font-family:sans-serif;color:#666'>Subject: <b>{subject}</b><br>"
                 f"To: {sub.name} &lt;{sub.email}&gt;</p><hr>{html}")
    return path


# =========================================================================== #
# GUI
# =========================================================================== #
INSTANCE_PORT = 47861  # localhost port used to detect an already running copy
_HELLO, _ACK = b"porssi-show", b"porssi-ok"


def _wake_existing_instance() -> bool:
    """If the app is already running, ask it to show its window and return True."""
    import socket
    try:
        with socket.create_connection(("127.0.0.1", INSTANCE_PORT), timeout=1) as s:
            s.sendall(_HELLO)
            return s.recv(16) == _ACK
    except OSError:
        return False


def _listen_for_other_instances(on_show) -> None:
    import socket
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        srv.bind(("127.0.0.1", INSTANCE_PORT))
    except OSError:
        return  # port taken by something else – just run without the guard
    srv.listen(2)

    def loop():
        while True:
            try:
                conn, _ = srv.accept()
                with conn:
                    conn.settimeout(2)
                    if conn.recv(32) == _HELLO:
                        conn.sendall(_ACK)
                        on_show()
            except OSError:
                pass
    threading.Thread(target=loop, daemon=True, name="InstanceListener").start()


def run_gui(minimized: bool = False) -> None:
    if _wake_existing_instance():
        log.info("App already running – brought the existing window to front.")
        return
    shortcuts.set_app_id()
    import tkinter as tk
    from tkinter import messagebox, simpledialog, ttk
    from tkinter.scrolledtext import ScrolledText

    RATING_BG = {CHEAP: "#d6f5dd", EXPENSIVE: "#fbd9d6"}
    BAR = {CHEAP: "#2e9e4f", EXPENSIVE: "#d0443a", "normal": "#8a96a3"}

    class QueueLogHandler(logging.Handler):
        def __init__(self, q):
            super().__init__()
            self.q = q

        def emit(self, record):
            self.q.put(self.format(record))

    # ------------------------------------------------------------------ #
    class SubscriberDialog(tk.Toplevel):
        def __init__(self, parent, sub: Subscriber | None):
            super().__init__(parent)
            self.title("Edit subscriber" if sub else "Add subscriber")
            self.transient(parent)
            self.resizable(False, False)
            self.result: Subscriber | None = None
            self.original = sub
            s = sub or Subscriber(name="", email="")

            self.v = {
                "name": tk.StringVar(value=s.name),
                "email": tk.StringVar(value=s.email),
                "active": tk.BooleanVar(value=s.active),
                "language": tk.StringVar(value=s.language),
                "include_tomorrow": tk.BooleanVar(value=s.include_tomorrow),
                "cheap_hours": tk.IntVar(value=s.cheap_hours),
                "expensive_hours": tk.IntVar(value=s.expensive_hours),
                "window_hours": tk.IntVar(value=s.window_hours),
                "low_threshold": tk.StringVar(value="" if s.low_threshold is None else str(s.low_threshold)),
                "high_threshold": tk.StringVar(value="" if s.high_threshold is None else str(s.high_threshold)),
            }
            f = ttk.Frame(self, padding=14)
            f.grid(sticky="nsew")
            rows = [
                ("Name", ttk.Entry(f, textvariable=self.v["name"], width=34)),
                ("Email", ttk.Entry(f, textvariable=self.v["email"], width=34)),
                ("Email language", ttk.Combobox(f, textvariable=self.v["language"], values=("fi", "en"),
                                                state="readonly", width=6)),
                ("Cheapest hours to recommend", ttk.Spinbox(f, from_=1, to=12, textvariable=self.v["cheap_hours"], width=6)),
                ("Priciest hours to warn about", ttk.Spinbox(f, from_=1, to=12, textvariable=self.v["expensive_hours"], width=6)),
                ("Best continuous block (hours)", ttk.Spinbox(f, from_=1, to=8, textvariable=self.v["window_hours"], width=6)),
                ("Always good at/below (c/kWh)", ttk.Entry(f, textvariable=self.v["low_threshold"], width=8)),
                ("Always avoid at/above (c/kWh)", ttk.Entry(f, textvariable=self.v["high_threshold"], width=8)),
            ]
            for i, (label, widget) in enumerate(rows):
                ttk.Label(f, text=label).grid(row=i, column=0, sticky="w", pady=3, padx=(0, 10))
                widget.grid(row=i, column=1, sticky="w", pady=3)
            r = len(rows)
            ttk.Checkbutton(f, text="Include tomorrow's prices", variable=self.v["include_tomorrow"]).grid(
                row=r, column=0, columnspan=2, sticky="w", pady=3)
            ttk.Checkbutton(f, text="Active (receives daily email)", variable=self.v["active"]).grid(
                row=r + 1, column=0, columnspan=2, sticky="w", pady=3)
            ttk.Label(f, text="Notes").grid(row=r + 2, column=0, sticky="nw", pady=3)
            self.notes = tk.Text(f, width=34, height=3)
            self.notes.insert("1.0", s.notes)
            self.notes.grid(row=r + 2, column=1, sticky="w", pady=3)
            ttk.Label(f, text="Leave thresholds empty to rank hours only relative to the day.",
                      foreground="#666").grid(row=r + 3, column=0, columnspan=2, sticky="w", pady=(6, 0))

            btns = ttk.Frame(f)
            btns.grid(row=r + 4, column=0, columnspan=2, sticky="e", pady=(12, 0))
            ttk.Button(btns, text="Cancel", command=self.destroy).pack(side="right", padx=4)
            ttk.Button(btns, text="Save", command=self.on_save).pack(side="right")
            self.bind("<Return>", lambda e: self.on_save() if e.widget is not self.notes else None)
            self.bind("<Escape>", lambda e: self.destroy())
            rows[0][1].focus_set()
            self.grab_set()
            self.wait_window()

        def _threshold(self, key):
            raw = self.v[key].get().strip().replace(",", ".")
            return float(raw) if raw else None

        def on_save(self):
            try:
                sub = Subscriber(
                    name=self.v["name"].get().strip(),
                    email=self.v["email"].get().strip(),
                    active=self.v["active"].get(),
                    language=self.v["language"].get(),
                    include_tomorrow=self.v["include_tomorrow"].get(),
                    cheap_hours=int(self.v["cheap_hours"].get()),
                    expensive_hours=int(self.v["expensive_hours"].get()),
                    window_hours=int(self.v["window_hours"].get()),
                    low_threshold=self._threshold("low_threshold"),
                    high_threshold=self._threshold("high_threshold"),
                    notes=self.notes.get("1.0", "end").strip(),
                )
            except (ValueError, tk.TclError):
                messagebox.showerror("Invalid value", "Numbers must be numeric.", parent=self)
                return
            if self.original:
                sub.id = self.original.id
            errors = sub.validate()
            if errors:
                messagebox.showerror("Please check", "\n".join(errors), parent=self)
                return
            self.result = sub
            self.destroy()

    # ------------------------------------------------------------------ #
    class App(tk.Tk):
        def __init__(self):
            super().__init__()
            self.title("Pörssisähkö-apuri")
            shortcuts.apply_window_icon(self)
            self.geometry("1020x700")
            self.minsize(860, 560)
            self.settings = Settings.load()
            self.store = SubscriberStore()
            self.snap: PriceSnapshot | None = None
            self.ui_q: queue.Queue = queue.Queue()
            self.log_q: queue.Queue = queue.Queue()

            handler = QueueLogHandler(self.log_q)
            handler.setFormatter(logging.Formatter("%(asctime)s  %(levelname)-7s %(message)s", "%d.%m. %H:%M:%S"))
            logging.getLogger().addHandler(handler)

            style = ttk.Style(self)
            if "clam" in style.theme_names() and sys.platform.startswith("linux"):
                style.theme_use("clam")
            style.configure("Treeview", rowheight=22)
            style.configure("Big.TLabel", font=("TkDefaultFont", 11, "bold"))

            self.nb = ttk.Notebook(self)
            self.nb.pack(fill="both", expand=True, padx=8, pady=(8, 0))
            self._build_prices_tab()
            self._build_subscribers_tab()
            self._build_settings_tab()
            self._build_log_tab()

            self.status = tk.StringVar()
            bar = ttk.Frame(self, padding=(10, 4))
            bar.pack(fill="x")
            ttk.Label(bar, textvariable=self.status).pack(side="left")
            ttk.Button(bar, text="Send now to all active", command=self.send_all).pack(side="right")

            self.scheduler = DailyScheduler(self.store, lambda: self.settings,
                                            on_status=lambda s: self.ui_q.put(lambda: self.status.set(s)))
            self.scheduler.start()
            self.status.set(self.scheduler.status_text())
            self.protocol("WM_DELETE_WINDOW", self.on_close)
            self.after(100, self._poll)
            _listen_for_other_instances(lambda: self.ui_q.put(self.bring_to_front))
            self.refresh_prices()

        def bring_to_front(self):
            self.deiconify()
            self.lift()
            self.attributes("-topmost", True)
            self.after(300, lambda: self.attributes("-topmost", False))
            self.focus_force()

        # ---- threading helpers ---------------------------------------- #
        def _poll(self):
            while not self.ui_q.empty():
                self.ui_q.get_nowait()()
            while not self.log_q.empty():
                self.log_text.configure(state="normal")
                self.log_text.insert("end", self.log_q.get_nowait() + "\n")
                self.log_text.see("end")
                self.log_text.configure(state="disabled")
            self.after(150, self._poll)

        def run_bg(self, fn, on_done=None, busy="Working…"):
            self.config(cursor="watch")
            self.status.set(busy)

            def worker():
                try:
                    res = fn()
                    err = None
                except Exception as exc:  # noqa: BLE001
                    log.exception("%s", exc)
                    res, err = None, exc

                def finish():
                    self.config(cursor="")
                    self.status.set(self.scheduler.status_text())
                    if err:
                        messagebox.showerror("Error", str(err))
                    elif on_done:
                        on_done(res)
                self.ui_q.put(finish)
            threading.Thread(target=worker, daemon=True).start()

        def with_snapshot(self, then):
            """Run `then(snap)` with fresh-enough prices (re-fetch if older than 30 min)."""
            if self.snap and (datetime.now(HELSINKI) - self.snap.fetched_at).total_seconds() < 1800 \
                    and self.snap.today == datetime.now(HELSINKI).date():
                then(self.snap)
            else:
                self.run_bg(lambda: get_snapshot(self.settings),
                            lambda s: (self._set_snapshot(s), then(s)), "Fetching prices…")

        # ---- Prices tab ----------------------------------------------- #
        def _build_prices_tab(self):
            tab = ttk.Frame(self.nb, padding=10)
            self.nb.add(tab, text="  Prices  ")
            top = ttk.Frame(tab)
            top.pack(fill="x")
            ttk.Button(top, text="⟳ Refresh", command=self.refresh_prices).pack(side="left")
            self.src_label = ttk.Label(top, text="", foreground="#555")
            self.src_label.pack(side="left", padx=12)

            self.chart = tk.Canvas(tab, height=210, background="white", highlightthickness=1,
                                   highlightbackground="#ccd")
            self.chart.pack(fill="x", pady=8)
            self.chart.bind("<Configure>", lambda e: self.draw_chart())

            days = ttk.Frame(tab)
            days.pack(fill="both", expand=True)
            self.day_views = []
            for col, label in enumerate(("Today", "Tomorrow")):
                box = ttk.Frame(days)
                box.grid(row=0, column=col, sticky="nsew", padx=(0 if col == 0 else 8, 0))
                days.columnconfigure(col, weight=1)
                days.rowconfigure(0, weight=1)
                title = ttk.Label(box, text=label, style="Big.TLabel")
                title.pack(anchor="w")
                summary = ttk.Label(box, text="", justify="left", wraplength=460)
                summary.pack(anchor="w", pady=(2, 6))
                tree = ttk.Treeview(box, columns=("hour", "price", "rating"), show="headings", height=10)
                for c, w, t in (("hour", 90, "Hour"), ("price", 90, "c/kWh"), ("rating", 120, "")):
                    tree.heading(c, text=t)
                    tree.column(c, width=w, anchor="center")
                tree.tag_configure(CHEAP, background=RATING_BG[CHEAP])
                tree.tag_configure(EXPENSIVE, background=RATING_BG[EXPENSIVE])
                sb = ttk.Scrollbar(box, orient="vertical", command=tree.yview)
                tree.configure(yscrollcommand=sb.set)
                sb.pack(side="right", fill="y")
                tree.pack(fill="both", expand=True)
                self.day_views.append((title, summary, tree))

        def refresh_prices(self):
            self.run_bg(lambda: get_snapshot(self.settings), self._set_snapshot, "Fetching prices…")

        def _day_analyses(self):
            snap = self.snap
            return [analyze_day(d, snap.hourly(d)) for d in (snap.today, snap.tomorrow)]

        def _set_snapshot(self, snap: PriceSnapshot):
            self.snap = snap
            self.src_label.config(text=f"Source: {snap.source} · fetched {snap.fetched_at:%d.%m. %H:%M}"
                                       "  ·  prices incl. VAT 25.5%")
            for (title, summary, tree), a, label in zip(self.day_views, self._day_analyses(),
                                                        ("Today", "Tomorrow")):
                title.config(text=f"{label} {a.day:%a %d.%m.}")
                tree.delete(*tree.get_children())
                if not a.available:
                    summary.config(text="Not published yet – day-ahead prices usually appear around 14:15.")
                    continue
                cheap = [h for h, r in a.rating.items() if r == CHEAP]
                pricey = [h for h, r in a.rating.items() if r == EXPENSIVE]
                bw = a.best_window
                summary.config(text=(
                    f"Avg {a.avg:.2f} · min {a.min:.2f} · max {a.max:.2f} c/kWh\n"
                    f"Use: {format_ranges(cheap) or '–'}    Avoid: {format_ranges(pricey) or '–'}\n"
                    f"Best {bw.hours} h block: {bw.start.hour:02d}–{bw.end_hour:02d} ({bw.avg:.2f})"))
                for h, p in a.hours:
                    r = a.rating[h]
                    tree.insert("", "end", values=(f"{h.hour:02d}–{(h.hour + 1) % 24:02d}", f"{p:.2f}",
                                                   {CHEAP: "cheap ✓", EXPENSIVE: "avoid ✗"}.get(r, "")),
                                tags=(r,))
            self.draw_chart()

        def draw_chart(self):
            c = self.chart
            c.delete("all")
            w, h = c.winfo_width(), c.winfo_height()
            if not self.snap or w < 50:
                c.create_text(w / 2, h / 2, text="No price data yet", fill="#888")
                return
            today, tomorrow = self._day_analyses()
            slots = [(hh, p, today.rating[hh]) for hh, p in today.hours]
            n_today = len(slots)
            slots += [(hh, p, tomorrow.rating[hh]) for hh, p in tomorrow.hours]
            total = n_today + max(len(tomorrow.hours), 24)
            prices = [p for _, p, _ in slots]
            vmax, vmin = max(max(prices), 1.0), min(min(prices), 0.0)
            L, R, T, B = 44, 10, 18, 22
            pw, ph = w - L - R, h - T - B
            y = lambda v: T + ph * (vmax - v) / (vmax - vmin)  # noqa: E731
            bw = pw / total

            for i in range(5):  # gridlines
                v = vmin + (vmax - vmin) * i / 4
                c.create_line(L, y(v), w - R, y(v), fill="#eceff3")
                c.create_text(L - 6, y(v), text=f"{v:.1f}", anchor="e", fill="#666", font=("TkDefaultFont", 8))
            c.create_text(4, 6, text="c/kWh", anchor="nw", fill="#666", font=("TkDefaultFont", 8))

            now = datetime.now(HELSINKI)
            for i, (hh, p, r) in enumerate(slots):
                x0 = L + i * bw + 1
                c.create_rectangle(x0, y(max(p, 0)), x0 + bw - 2, y(min(p, 0)), fill=BAR[r], outline="")
                if hh <= now < hh.replace(minute=59, second=59):
                    c.create_rectangle(x0 - 1, T, x0 + bw - 1, h - B, outline="#1f5fbf", width=2)
                if hh.hour % 3 == 0:
                    c.create_text(x0 + bw / 2, h - B + 10, text=f"{hh.hour:02d}", fill="#666",
                                  font=("TkDefaultFont", 8))
            sep = L + n_today * bw
            c.create_line(sep, 4, sep, h - B, fill="#99a", dash=(3, 3))
            c.create_text(L + 4, 4, text="Today", anchor="nw", fill="#333", font=("TkDefaultFont", 9, "bold"))
            c.create_text(sep + 4, 4, text="Tomorrow", anchor="nw", fill="#333", font=("TkDefaultFont", 9, "bold"))
            if not tomorrow.available:
                c.create_text(sep + (w - R - sep) / 2, T + ph / 2, text="Not published yet", fill="#999")

        # ---- Subscribers tab ------------------------------------------ #
        def _build_subscribers_tab(self):
            tab = ttk.Frame(self.nb, padding=10)
            self.nb.add(tab, text="  Subscribers  ")
            cols = (("name", "Name", 150), ("email", "Email", 220), ("active", "Active", 60),
                    ("lang", "Lang", 50), ("cheap", "Cheap h", 65), ("avoid", "Avoid h", 65),
                    ("window", "Block h", 65), ("low", "Good ≤", 65), ("high", "Avoid ≥", 65))
            left = ttk.Frame(tab)
            left.pack(side="left", fill="both", expand=True)
            self.sub_tree = ttk.Treeview(left, columns=[c[0] for c in cols], show="headings", selectmode="extended")
            for key, label, width in cols:
                self.sub_tree.heading(key, text=label)
                self.sub_tree.column(key, width=width, anchor="w" if key in ("name", "email") else "center")
            self.sub_tree.tag_configure("inactive", foreground="#999")
            self.sub_tree.pack(fill="both", expand=True)
            self.sub_tree.bind("<Double-1>", lambda e: self.edit_sub())
            self.sub_tree.bind("<Delete>", lambda e: self.remove_sub())

            path_row = ttk.Frame(left)
            path_row.pack(fill="x", pady=(6, 0))
            ttk.Label(path_row, text=f"Saved in: {SUBSCRIBERS_FILE}", foreground="#555").pack(side="left")
            self.sub_count = ttk.Label(path_row, text="")
            self.sub_count.pack(side="right")

            right = ttk.Frame(tab, padding=(10, 0, 0, 0))
            right.pack(side="right", fill="y")
            for text, cmd in (("Add…", self.add_sub), ("Edit…", self.edit_sub), ("Remove", self.remove_sub),
                              ("Activate / pause", self.toggle_sub), (None, None),
                              ("Preview email", self.preview_sub), ("Send to selected", self.send_selected),
                              (None, None), ("Open subscriber file", lambda: open_path(SUBSCRIBERS_FILE)),
                              ("Open data folder", lambda: open_path(DATA_DIR)),
                              ("Reload from file", self.reload_subs)):
                if text is None:
                    ttk.Separator(right).pack(fill="x", pady=8)
                else:
                    ttk.Button(right, text=text, command=cmd, width=20).pack(pady=2)
            self.reload_subs(quiet=True)

        def reload_subs(self, quiet=False):
            try:
                self.store.load()
            except Exception as exc:  # noqa: BLE001
                messagebox.showerror("Could not read subscriber file", str(exc))
                return
            t = self.sub_tree
            sel = set(t.selection())
            t.delete(*t.get_children())
            for s in self.store.subscribers:
                t.insert("", "end", iid=s.id, tags=() if s.active else ("inactive",), values=(
                    s.name, s.email, "yes" if s.active else "paused", s.language, s.cheap_hours,
                    s.expensive_hours, s.window_hours,
                    "" if s.low_threshold is None else s.low_threshold,
                    "" if s.high_threshold is None else s.high_threshold))
            t.selection_set([i for i in sel if t.exists(i)])
            self.sub_count.config(text=f"{len(self.store.active())} active / {len(self.store.subscribers)} total")
            if not quiet:
                log.info("Subscriber list reloaded from file.")

        def _selected(self):
            subs = [self.store.get(i) for i in self.sub_tree.selection()]
            subs = [s for s in subs if s]
            if not subs:
                messagebox.showinfo("No selection", "Select one or more subscribers first.")
            return subs

        def add_sub(self):
            d = SubscriberDialog(self, None)
            if d.result:
                try:
                    self.store.add(d.result)
                    log.info("Added subscriber %s <%s>", d.result.name, d.result.email)
                except ValueError as exc:
                    messagebox.showerror("Duplicate", str(exc))
                self.reload_subs(quiet=True)

        def edit_sub(self):
            subs = self._selected()
            if not subs:
                return
            d = SubscriberDialog(self, subs[0])
            if d.result:
                if any(s.email.lower() == d.result.email.lower() and s.id != d.result.id
                       for s in self.store.subscribers):
                    messagebox.showerror("Duplicate", f"{d.result.email} is already subscribed.")
                    return
                self.store.update(d.result)
                log.info("Updated subscriber %s", d.result.email)
                self.reload_subs(quiet=True)

        def remove_sub(self):
            subs = self._selected()
            if subs and messagebox.askyesno(
                    "Remove", "Remove " + ", ".join(s.email for s in subs) + "?"):
                for s in subs:
                    self.store.remove(s.id)
                    log.info("Removed subscriber %s", s.email)
                self.reload_subs(quiet=True)

        def toggle_sub(self):
            for s in self._selected():
                s.active = not s.active
                self.store.update(s)
            self.reload_subs(quiet=True)

        def preview_sub(self):
            subs = self._selected()
            if subs:
                self.with_snapshot(lambda snap: [webbrowser.open(Path(write_preview(s, snap)).as_uri())
                                                 for s in subs[:5]])

        def send_selected(self):
            subs = self._selected()
            if subs and messagebox.askyesno("Send", f"Send today's email to {len(subs)} subscriber(s) now?"):
                self.with_snapshot(lambda snap: self.run_bg(
                    lambda: send_to(subs, self.settings, snap), self._report_send, "Sending…"))

        def send_all(self):
            n = len(self.store.active())
            if not n:
                messagebox.showinfo("Nothing to send", "There are no active subscribers.")
                return
            if messagebox.askyesno("Send", f"Send today's email to all {n} active subscriber(s) now?"):
                self.with_snapshot(lambda snap: self.run_bg(
                    lambda: send_to(self.store.active(), self.settings, snap), self._report_send, "Sending…"))

        def _report_send(self, res):
            sent, errors = res
            if errors:
                messagebox.showwarning("Sent with errors", f"Sent {sent}. Failed:\n" + "\n".join(errors))
            else:
                messagebox.showinfo("Sent", f"Email sent to {sent} subscriber(s).")

        # ---- Settings tab --------------------------------------------- #
        def _build_settings_tab(self):
            tab = ttk.Frame(self.nb, padding=14)
            self.nb.add(tab, text="  Settings  ")
            s = self.settings
            self.sv = {
                "smtp_host": tk.StringVar(value=s.smtp_host),
                "smtp_port": tk.StringVar(value=str(s.smtp_port)),
                "smtp_security": tk.StringVar(value=s.smtp_security),
                "smtp_user": tk.StringVar(value=s.smtp_user),
                "smtp_password": tk.StringVar(value=s.smtp_password),
                "from_address": tk.StringVar(value=s.from_address),
                "from_name": tk.StringVar(value=s.from_name),
                "auto_send": tk.BooleanVar(value=s.auto_send),
                "send_time": tk.StringVar(value=s.send_time),
                "retry_until": tk.StringVar(value=s.retry_until),
                "price_source": tk.StringVar(value=s.price_source),
            }
            mail = ttk.LabelFrame(tab, text="Email (SMTP)", padding=10)
            mail.grid(row=0, column=0, sticky="nsew", padx=(0, 10))
            sched = ttk.LabelFrame(tab, text="Schedule & data", padding=10)
            sched.grid(row=0, column=1, sticky="nsew")

            def row(parent, r, label, widget, hint=""):
                ttk.Label(parent, text=label).grid(row=r, column=0, sticky="w", pady=3, padx=(0, 8))
                widget.grid(row=r, column=1, sticky="w", pady=3)
                if hint:
                    ttk.Label(parent, text=hint, foreground="#777").grid(row=r, column=2, sticky="w", padx=6)

            row(mail, 0, "SMTP server", ttk.Entry(mail, textvariable=self.sv["smtp_host"], width=28))
            row(mail, 1, "Port", ttk.Entry(mail, textvariable=self.sv["smtp_port"], width=8), "587 / 465")
            row(mail, 2, "Security", ttk.Combobox(mail, textvariable=self.sv["smtp_security"],
                                                  values=("starttls", "ssl", "none"), state="readonly", width=10))
            row(mail, 3, "Username", ttk.Entry(mail, textvariable=self.sv["smtp_user"], width=28))
            row(mail, 4, "Password", ttk.Entry(mail, textvariable=self.sv["smtp_password"], show="•", width=28),
                "Gmail: use an App Password")
            row(mail, 5, "From address", ttk.Entry(mail, textvariable=self.sv["from_address"], width=28))
            row(mail, 6, "From name", ttk.Entry(mail, textvariable=self.sv["from_name"], width=28))
            ttk.Button(mail, text="Send test email…", command=self.test_email).grid(
                row=7, column=1, sticky="w", pady=(10, 0))

            ttk.Checkbutton(sched, text="Send automatically every day", variable=self.sv["auto_send"]).grid(
                row=0, column=0, columnspan=2, sticky="w", pady=3)
            row(sched, 1, "Send time (HH:MM)", ttk.Entry(sched, textvariable=self.sv["send_time"], width=8))
            row(sched, 2, "Wait for tomorrow's prices until",
                ttk.Entry(sched, textvariable=self.sv["retry_until"], width=8))
            row(sched, 3, "Price source", ttk.Combobox(sched, textvariable=self.sv["price_source"],
                                                       values=SOURCES, state="readonly", width=16))
            ttk.Label(sched, wraplength=330, foreground="#666", justify="left", text=(
                "Auto-send runs while this app is open. Tomorrow's prices are published around 14:15, "
                "so a send time of 15:00 or later is recommended. To send even when the app is closed, "
                "schedule 'python main.py --send-now' with Windows Task Scheduler or cron (see README).")
            ).grid(row=4, column=0, columnspan=3, sticky="w", pady=(10, 0))

            ttk.Button(tab, text="Save settings", command=self.save_settings).grid(
                row=1, column=0, sticky="w", pady=14)

            win = ttk.LabelFrame(tab, text="Desktop icon & startup", padding=10)
            win.grid(row=2, column=0, columnspan=2, sticky="ew")
            if shortcuts.IS_WINDOWS:
                ttk.Button(win, text="Create desktop & Start menu icon",
                           command=self.make_shortcuts).grid(row=0, column=0, sticky="w")
                ttk.Button(win, text="Remove icons", command=self.drop_shortcuts).grid(
                    row=0, column=1, sticky="w", padx=8)
                self.autostart_var = tk.BooleanVar(value=shortcuts.autostart_enabled())
                ttk.Checkbutton(win, text="Start automatically when I log in to Windows (minimised)",
                                variable=self.autostart_var, command=self.toggle_autostart).grid(
                    row=1, column=0, columnspan=2, sticky="w", pady=(8, 0))
            else:
                ttk.Label(win, foreground="#666", text=(
                    "Automatic icon and startup setup is available on Windows. "
                    "On other systems, see the README.")).grid(row=0, column=0, sticky="w")

            ttk.Label(tab, text=f"Settings file: {os.path.join(DATA_DIR, 'settings.json')}",
                      foreground="#555").grid(row=3, column=0, columnspan=2, sticky="w", pady=(10, 0))

        def make_shortcuts(self):
            try:
                shortcuts.create_shortcuts()
                log.info("Created desktop and Start menu shortcuts.")
                messagebox.showinfo("Done", "The Pörssisähkö-apuri icon is now on your desktop "
                                            "and in the Start menu.")
            except Exception as exc:  # noqa: BLE001
                messagebox.showerror("Could not create icon", str(exc))

        def drop_shortcuts(self):
            try:
                shortcuts.remove_shortcuts()
                log.info("Removed desktop and Start menu shortcuts.")
            except Exception as exc:  # noqa: BLE001
                messagebox.showerror("Could not remove icon", str(exc))

        def toggle_autostart(self):
            want = self.autostart_var.get()
            try:
                shortcuts.set_autostart(want)
                log.info("Start at login %s.", "enabled" if want else "disabled")
            except Exception as exc:  # noqa: BLE001
                self.autostart_var.set(not want)
                messagebox.showerror("Could not change startup setting", str(exc))

        def _settings_from_form(self) -> Settings:
            import re
            v = self.sv
            for key in ("send_time", "retry_until"):
                if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", v[key].get().strip()):
                    raise ValueError(f"{key.replace('_', ' ').capitalize()} must be HH:MM, e.g. 15:00")
            return Settings(
                smtp_host=v["smtp_host"].get().strip(), smtp_port=int(v["smtp_port"].get()),
                smtp_security=v["smtp_security"].get(), smtp_user=v["smtp_user"].get().strip(),
                smtp_password=v["smtp_password"].get(), from_address=v["from_address"].get().strip(),
                from_name=v["from_name"].get().strip(), auto_send=v["auto_send"].get(),
                send_time=v["send_time"].get().strip(), retry_until=v["retry_until"].get().strip(),
                price_source=v["price_source"].get())

        def save_settings(self):
            try:
                self.settings = self._settings_from_form()
            except ValueError as exc:
                messagebox.showerror("Invalid settings", str(exc))
                return
            self.settings.save()
            self.status.set(self.scheduler.status_text())
            log.info("Settings saved.")
            messagebox.showinfo("Saved", "Settings saved.")

        def test_email(self):
            try:
                settings = self._settings_from_form()
            except ValueError as exc:
                messagebox.showerror("Invalid settings", str(exc))
                return
            addr = simpledialog.askstring("Test email", "Send a test email to:",
                                          initialvalue=settings.from_address or settings.smtp_user, parent=self)
            if not addr:
                return
            test_sub = Subscriber(name="Test", email=addr, language="fi")
            self.with_snapshot(lambda snap: self.run_bg(
                lambda: send_to([test_sub], settings, snap), self._report_send, "Sending test…"))

        # ---- Log tab --------------------------------------------------- #
        def _build_log_tab(self):
            tab = ttk.Frame(self.nb, padding=10)
            self.nb.add(tab, text="  Log  ")
            self.log_text = ScrolledText(tab, height=10, state="disabled", font=("Consolas", 9))
            self.log_text.pack(fill="both", expand=True)

        def on_close(self):
            if self.settings.auto_send and not messagebox.askyesno(
                    "Quit", "Automatic daily emails are only sent while the app is running. Quit anyway?"):
                return
            self.scheduler.stop()
            self.destroy()

    app = App()
    if minimized:
        app.iconify()
    app.mainloop()


# =========================================================================== #
# CLI
# =========================================================================== #
def main() -> None:
    parser = argparse.ArgumentParser(description="Pörssisähkö-apuri")
    parser.add_argument("--send-now", action="store_true", help="send to all active subscribers and exit")
    parser.add_argument("--force", action="store_true", help="with --send-now: don't wait for tomorrow's prices")
    parser.add_argument("--prices", action="store_true", help="print today's and tomorrow's prices and exit")
    parser.add_argument("--preview", action="store_true", help="write HTML previews for all subscribers")
    parser.add_argument("--dump-page", metavar="FILE", help="save raw porssisahkoa.fi HTML (debugging)")
    parser.add_argument("--minimized", action="store_true", help="start the GUI minimised (used at login)")
    parser.add_argument("--install", action="store_true",
                        help="Windows: create desktop + Start menu icon and start at login")
    parser.add_argument("--uninstall", action="store_true",
                        help="Windows: remove the icons and the start-at-login entry")
    args = parser.parse_args()

    os.makedirs(DATA_DIR, exist_ok=True)
    handlers = [logging.FileHandler(os.path.join(DATA_DIR, "app.log"), encoding="utf-8")]
    if sys.stderr:  # pythonw.exe has no console
        handlers.append(logging.StreamHandler())
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", handlers=handlers)

    settings = Settings.load()
    if args.install:
        shortcuts.create_shortcuts()
        shortcuts.set_autostart(True)
        print("Valmis: kuvake työpöydällä ja Käynnistä-valikossa, käynnistyy automaattisesti kirjautuessa.")
    elif args.uninstall:
        shortcuts.remove_shortcuts()
        shortcuts.set_autostart(False)
        print("Kuvakkeet ja automaattinen käynnistys poistettu.")
    elif args.dump_page:
        dump_raw_page(args.dump_page)
        print("Saved", args.dump_page)
    elif args.prices:
        snap = get_snapshot(settings)
        for d in (snap.today, snap.tomorrow):
            a = analyze_day(d, snap.hourly(d))
            print(f"\n{d:%a %d.%m.%Y}  ({snap.source})")
            if not a.available:
                print("  not published yet")
            for h, p in a.hours:
                print(f"  {h:%H}:00  {p:6.2f} c/kWh  {a.rating[h]}")
    elif args.preview:
        store = SubscriberStore()
        snap = get_snapshot(settings)
        for s in store.subscribers:
            print("Preview:", write_preview(s, snap))
    elif args.send_now:
        # Same logic as the cloud function: skips if today's email already went out
        # (so the GUI and a scheduled task never double-send), unless --force.
        outcome = run_scheduled(SubscriberStore(), settings, force=args.force)
        print(f"Result: {outcome['result']} ({outcome['sent']} sent, {len(outcome['errors'])} failed)")
        for err in outcome["errors"]:
            print("  FAILED:", err)
        # Exit codes for schedulers: 0 ok, 1 some emails failed, 2 waiting for prices
        sys.exit(1 if outcome["errors"] else 2 if outcome["result"] == "waiting" else 0)
    else:
        try:
            run_gui(minimized=args.minimized)
        except Exception:
            # Without a console (pythonw) a crash would be invisible – log it and show it.
            log.exception("The app crashed")
            try:
                import tkinter as tk
                from tkinter import messagebox
                r = tk.Tk()
                r.withdraw()
                messagebox.showerror("Pörssisähkö-apuri",
                                     f"The app stopped because of an error. Details are in\n"
                                     f"{os.path.join(DATA_DIR, 'app.log')}")
            except Exception:
                pass
            raise


if __name__ == "__main__":
    main()

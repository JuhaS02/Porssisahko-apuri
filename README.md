# Pörssisähkö-apuri

A Python desktop app (Tkinter) that fetches Finnish spot electricity prices from
[porssisahkoa.fi](https://www.porssisahkoa.fi/) and emails each subscriber a daily
summary of today's and tomorrow's prices, with advice on which hours to use
electricity (cheap) and which to avoid (expensive).

The same code can also run in the cloud (AWS Lambda), with the infrastructure
written as Terraform code. See **[docs/PILVI.md](docs/PILVI.md)** (in Finnish) for the
cloud learning guide. You can practise all of it on your own machine for free.

## Desktop setup (Windows)

1. Install Python 3.9+ from python.org.
2. Unzip this folder somewhere permanent (not Downloads).
3. Double-click **`asenna.bat`**. It installs the packages, puts a
   **Pörssisähkö-apuri** icon on the desktop and in the Start menu, and starts the app
   (minimised) whenever you log in to Windows.
4. In the app, open **Settings**, fill in your SMTP details, click **Save settings**,
   then **Send test email…**.

The same controls are in the app under **Settings → Desktop icon & startup**.
Command-line equivalents: `python main.py --install` and `python main.py --uninstall`.
If you move the folder, run `asenna.bat` again.

Other systems: `pip install -r requirements.txt` then `python main.py`
(on Linux you may need `sudo apt install python3-tk`).

### Gmail
- SMTP server `smtp.gmail.com`, port `587`, security `starttls`
- Username and From address: your Gmail address
- Password: an **App Password** (https://myaccount.google.com/apppasswords; needs
  2-Step Verification), not your normal password.

The password is stored in plain text in `data/settings.json`. To avoid that, leave
the field empty and set the environment variable `PORSSI_SMTP_PASSWORD` instead.

## Using the app

| Tab | What it does |
|---|---|
| **Prices** | Chart and hourly tables for today and tomorrow, colour-coded cheap/expensive, plus the best continuous block. |
| **Subscribers** | Add, edit (double-click), remove, pause/activate, preview the email, send to selected. |
| **Settings** | SMTP account, daily send time, how long to wait for tomorrow's prices, price source, desktop icon & startup. |
| **Log** | What the app has fetched and sent. |

Per-subscriber options: email language (fi/en), how many cheap/expensive hours to
flag, length of the best continuous block, optional absolute c/kWh limits, include
tomorrow, active/paused, notes.

Only one copy of the app runs at a time; clicking the icon again brings the open
window to the front.

## Daily sending

Next-day prices are published around 14:15 Finnish time, so the default send time is
**15:00**. If tomorrow's prices are late, the app retries every 15 minutes until the
"wait until" time (default 18:00), then sends what it has.

Auto-send works while the app is running. Other options:
- **Windows Task Scheduler / cron:** run `python main.py --send-now` daily. It skips
  days that have already been sent, so it never duplicates the app's own send.
  Exit codes: `0` ok, `1` some emails failed, `2` still waiting for prices.
- **Cloud:** see docs/PILVI.md.

## The subscriber file

`data/subscribers.json` is plain JSON and safe to edit by hand (click
**Reload from file** afterwards). See `examples/subscribers.example.json` for the format.

## Command-line options

```
python main.py                     # GUI
python main.py --minimized         # GUI, started minimised
python main.py --prices            # print today's/tomorrow's hourly prices
python main.py --preview           # write HTML email previews to data/
python main.py --send-now          # send to active subscribers (skips if already sent today)
python main.py --send-now --force  # send anyway
python main.py --install           # Windows: icon + start at login
python main.py --uninstall         # Windows: remove them
python main.py --dump-page page.html  # save the raw porssisahkoa.fi page for debugging
```

## Configuration by environment variables

Any setting can be overridden with `PORSSI_<SETTING>`, e.g. `PORSSI_SMTP_HOST`,
`PORSSI_SMTP_PORT`, `PORSSI_SEND_TIME`. Storage is chosen with `PORSSI_STORAGE`
(`file`, the default, or `s3` with `PORSSI_BUCKET`), and the data folder with
`PORSSI_DATA_DIR`. The container and the cloud function are configured this way.

## How prices are fetched

- **porssisahkoa.fi**: the app reads the page's embedded `__NEXT_DATA__` JSON
  (15-minute prices) and falls back to parsing the visible hourly table. Hourly prices
  are the average of the four 15-minute prices, as the site shows them.
- **porssisahko.net**: the public API is used automatically if porssisahkoa.fi can't
  be read, and to fill in tomorrow's prices if they're missing.

All prices are c/kWh including 25.5 % VAT.

## Project layout

```
main.py             GUI + command line
service.py          fetch → analyse → send; daily scheduler; run_scheduled() (shared with the cloud)
prices.py           porssisahkoa.fi / porssisahko.net fetching and parsing
analysis.py         cheap/expensive ranking, best/worst continuous block
emailer.py          Finnish/English email text + HTML, SMTP sending
storage.py          subscribers, settings, state – local files or S3
helsinki_tz.py      Finnish time zone (works without the tzdata package)
shortcuts.py        Windows desktop icon, Start menu entry, start at login
asenna.bat          one-click Windows setup
icon.ico / .png     app icon

lambda_handler.py   AWS Lambda entry point
scripts/            build_lambda.py – builds build/lambda.zip
infra/              Terraform: S3, SSM, IAM, Lambda, Scheduler, alarms, GitHub OIDC
Dockerfile, docker-compose.yml   container + local Mailpit / LocalStack
.github/workflows/  CI (tests, terraform validate) and manual deploy
tests/              pytest, including the cloud path against a fake AWS (moto)
docs/PILVI.md       cloud learning guide (Finnish)
examples/           example subscriber list, test payload
```

Run the tests with `pip install -r requirements-dev.txt` then `pytest`.

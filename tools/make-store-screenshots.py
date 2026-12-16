"""Retakes the Google Play phone screenshots, eight per language, from the real app on an emulator.

    python tools/make-store-screenshots.py [iOS DemoData folder] [serial]

The defaults are ../ledgerIos/DemoData and emulator-5554. Needs Pillow and adb, and an emulator with
English as the system language, the light theme and the debug build installed (`./gradlew installDebug`).

**It deletes the app's data on that device.** What it does:

1. Moves the dates of iOS's demo data so the data ends today, and imports it through Settings, as a user
   would.
2. Subscribes to Ledger Pro in the debug build's stand-in store, so the statistics open.
3. For each language: translates the names in the demo data, multiplies the amounts so they suit the
   currency, gives the transactions a time of day, sets the app's language and takes the pictures.

4. Makes the feature graphic, the 1024 x 500 banner on top of the listing, from two of the pictures, the
   app's name and one line of text, in the emulator's Roboto font.

The pictures are 1080 x 1920 PNG files without transparency, which is what Google Play asks for, in
fastlane/metadata/android/<Play locale>/images/phoneScreenshots, with featureGraphic.png one folder up.
The translated names are in store-demo-names.tsv next to this file.
"""
import calendar
import decimal
import html
import io
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from datetime import date, datetime

from PIL import Image, ImageDraw, ImageFont

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEMO = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "..", "ledgerIos", "DemoData")
SERIAL = sys.argv[2] if len(sys.argv) > 2 else "emulator-5554"
APP = "work.spyglee.ledger"
ACTIVITY = APP + "/work.spyglee.ladger.MainActivity"
# App language tag -> (Play locale, strings folder, column in store-demo-names.tsv, amounts multiplied by,
# the line on the feature graphic). The region in the tag picks the currency; see `withPhoneRegion` in
# ui/Formatting.kt.
LANGUAGES = {
    "en-IE": ("en-US", "values", None, 1, "See where your money goes"),
    "hr-HR": ("hr", "values-hr", 1, 1, "Vidite kamo odlazi vaš novac"),
    "uk-UA": ("uk", "values-uk", 2, 40, "Знайте, куди йдуть ваші гроші"),
    "pl-PL": ("pl-PL", "values-pl", 3, 4, "Zobacz, na co wydajesz pieniądze"),
}
# The demo data's last day, which this script moves to today.
DEMO_END = date(2026, 10, 29)
# Transactions with a date of their own decide whether a row stays; plans only have their dates moved.
DEMO_FILES = {
    "expenses.csv": ["date"], "incomes.csv": ["date"], "transfers.csv": ["date"],
    "receipt_items.csv": ["transaction_date"], "collection_transactions.csv": ["transaction_date"],
    "planned_transactions.csv": [], "accounts.csv": [], "categories.csv": [], "budgets.csv": [], "collections.csv": [],
}
PLAN_DATES = ["start_date", "end_date"]
DEVICE_FOLDER = "/sdcard/Download/ledger-demo"


def adb(*args, binary=False, check=True):
    result = subprocess.run(["adb", "-s", SERIAL, *args], capture_output=True, check=check)
    return result.stdout if binary else result.stdout.decode("utf-8", "replace")


def shell(command, check=True):
    return adb("shell", command, check=check)


def run_as(command):
    return shell(f"run-as {APP} sh -c '{command}'")


# --- the screen -------------------------------------------------------------------------------------------------

def nodes():
    """The texts and content descriptions on screen, each with the centre of its bounds."""
    shell("uiautomator dump /sdcard/ui.xml", check=False)
    found = []
    for node in re.findall(r"<node [^>]*>", shell("cat /sdcard/ui.xml")):
        bounds = re.search(r'bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', node)
        if not bounds:
            continue
        x1, y1, x2, y2 = map(int, bounds.groups())
        for attribute in ("text", "content-desc"):
            value = re.search(attribute + r'="([^"]*)"', node)
            if value and value.group(1):
                found.append((html.unescape(value.group(1)), (x1 + x2) // 2, (y1 + y2) // 2))
    return found


def find(*texts):
    for text, x, y in nodes():
        if text in texts:
            return x, y
    return None


def tap(*texts, wait=2.0, tries=5):
    """Taps the first node whose text or description is one of [texts]."""
    for _ in range(tries):
        position = find(*texts)
        if position:
            shell(f"input tap {position[0]} {position[1]}")
            time.sleep(wait)
            return
        time.sleep(1)
    raise SystemExit(f"Not on screen: {texts}")


def back(wait=1.5):
    shell("input keyevent 4")
    time.sleep(wait)


def swipe_up(wait=1.0):
    shell("input swipe 540 1500 540 700 400")
    time.sleep(wait)


def start_app():
    shell(f"am start -S -W -n {ACTIVITY}")
    time.sleep(4)  # The month chart sweeps in.


def shot(path):
    Image.open(io.BytesIO(adb("exec-out", "screencap", "-p", binary=True))).convert("RGB").save(path, optimize=True)


def status_bar(on):
    """The status bar's demo mode: 9:41, full signal and battery, no notification icons."""
    send = "am broadcast -a com.android.systemui.demo -e command "
    if not on:
        shell(send + "exit")
        return
    shell("settings put global sysui_demo_allowed 1")
    for command in ("enter", "clock -e hhmm 0941", "notifications -e visible false", "battery -e level 100 -e plugged false",
                    "network -e wifi show -e level 4 -e fully true", "network -e mobile show -e level 4 -e datatype none -e fully true"):
        shell(send + command)


def labels(folder):
    """The app's strings in one language, by resource name."""
    found = {}
    for name in ("strings.xml", "strings_android.xml"):
        text = open(os.path.join(ROOT, "app", "src", "main", "res", folder, name), encoding="utf-8").read()
        for key, value in re.findall(r'<string name="([^"]+)"[^>]*>(.*?)</string>', text, re.S):
            found[key] = html.unescape(value).replace("\\'", "'").replace('\\"', '"')
    return found


# --- the demo data ----------------------------------------------------------------------------------------------

def shift_demo_data(folder, today):
    """Copies iOS's demo data with every date moved whole months later, and nothing after today."""
    months = (today.year - DEMO_END.year) * 12 + today.month - DEMO_END.month

    def moved(text):
        day, month, year = map(int, text.split("."))
        index = month - 1 + months
        year, month = year + index // 12, index % 12 + 1
        return date(year, month, min(day, calendar.monthrange(year, month)[1]))

    for name, row_dates in DEMO_FILES.items():
        lines = open(os.path.join(DEMO, name), encoding="utf-8").read().splitlines()
        head = lines[0].split(";")
        kept = [lines[0]]
        for line in filter(None, lines[1:]):
            row = line.split(";")
            keep = True
            for column in row_dates + (PLAN_DATES if name == "planned_transactions.csv" else []):
                index = head.index(column)
                if row[index]:
                    day = moved(row[index])
                    keep = keep and not (column in row_dates and day > today)
                    row[index] = day.strftime("%d.%m.%Y")
            if keep:
                kept.append(";".join(row))
        with open(os.path.join(folder, name), "w", encoding="utf-8", newline="\n") as file:
            file.write("\n".join(kept) + "\n")


def import_demo_data(folder, strings):
    shell(f"pm clear {APP}")
    # The setting that says the default accounts and categories exist already, so only the demo's are there:
    # a Preferences DataStore file with `didSeedDefaultData = true`.
    seeded = os.path.join(folder, "settings.preferences_pb")
    with open(seeded, "wb") as file:
        file.write(b"\x0a\x18\x0a\x12didSeedDefaultData\x12\x02\x08\x01")
    adb("push", seeded, "/data/local/tmp/settings.preferences_pb")
    run_as("mkdir -p files/datastore && cp /data/local/tmp/settings.preferences_pb files/datastore/")
    shell(f"rm -rf {DEVICE_FOLDER}; mkdir -p {DEVICE_FOLDER}")
    for name in DEMO_FILES:
        adb("push", os.path.join(folder, name), f"{DEVICE_FOLDER}/{name}")
        # Without this the file picker doesn't list the file.
        shell(f"am broadcast -a android.intent.action.MEDIA_SCANNER_SCAN_FILE -d file://{DEVICE_FOLDER}/{name}")
    start_app()
    tap(strings["settings"])
    tap(strings["import_csv"], wait=3)
    # The system's file picker opens on "Recent", with the files just pushed on top.
    x, y = find("accounts.csv") or sys.exit("The file picker doesn't show the demo files.")
    shell(f"input swipe {x} {y} {x} {y} 900")
    time.sleep(1)
    tap("More options", wait=1)
    tap("Select all", wait=1)
    if not find(f"{len(DEMO_FILES)} selected"):
        raise SystemExit("The file picker's recent files hold more than the demo files; clear them and try again.")
    tap("Select", wait=6)
    tap(strings["ok"], wait=1)
    shell(f"rm -rf {DEVICE_FOLDER}")
    # Still in Settings: the statistics are locked, and the first one opens the paywall.
    tap(strings["income_expense"])
    tap(strings["pro_subscribe"], wait=3)


def pull_database(folder):
    shell(f"am force-stop {APP}")
    for name in ("ladger.db", "ladger.db-wal", "ladger.db-shm"):
        with open(os.path.join(folder, name), "wb") as file:
            file.write(adb("exec-out", "run-as", APP, "cat", f"databases/{name}", binary=True, check=False))
    path = os.path.join(folder, "ladger.db")
    database = sqlite3.connect(path)
    database.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    database.execute("PRAGMA journal_mode=DELETE")  # One file; the app switches back by itself.
    database.close()
    return path


def push_database(path):
    shell(f"am force-stop {APP}")
    adb("push", path, "/data/local/tmp/ladger.db")
    run_as("cp /data/local/tmp/ladger.db databases/ladger.db && rm -f databases/ladger.db-wal databases/ladger.db-shm")


def names(column):
    """English name -> the name in [column] of store-demo-names.tsv."""
    found = {}
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "store-demo-names.tsv"), encoding="utf-8") as file:
        for line in file.read().splitlines()[1:]:
            cells = line.split("\t")
            if len(cells) > column:
                found[cells[0]] = cells[column]
    return found


def localize(base, path, column, factor, now):
    """A copy of the database with translated names, amounts times [factor] and a time of day on every transaction."""
    shutil.copyfile(base, path)
    database = sqlite3.connect(path)
    for row_id, start in database.execute("SELECT id, date FROM transactions").fetchall():
        # The import knows days only, which would show 00:00 on every row. Between 9:00 and 19:00, never later than now.
        moment = min(start + (540 + row_id * 37 % 600) * 60_000, int(now.timestamp() * 1000) - 300_000)
        database.execute("UPDATE transactions SET date = ? WHERE id = ?", (moment, row_id))
    if factor != 1:
        for table, columns in (("transactions", ["amount"]), ("sources", ["initValue"]), ("planned_transactions", ["amount"]),
                               ("budgets", ["monthlyLimit"]), ("receipt_items", ["unitPrice", "totalPrice"])):
            for column_name in columns:
                for row_id, value in database.execute(f"SELECT id, {column_name} FROM {table} WHERE {column_name} IS NOT NULL").fetchall():
                    scaled = format((decimal.Decimal(value) * factor).normalize(), "f")
                    database.execute(f"UPDATE {table} SET {column_name} = ? WHERE id = ?", (scaled, row_id))
    if column:
        translated = names(column)
        for table, column_name in (("categories", "name"), ("sources", "name"), ("collections", "name"),
                                   ("transactions", "note"), ("planned_transactions", "note"), ("receipt_items", "name")):
            for english, local in translated.items():
                database.execute(f"UPDATE {table} SET {column_name} = ? WHERE {column_name} = ?", (local, english))
        database.execute("UPDATE receipt_items SET normalizedName = lower(name)")
    # The newest receipt whose shop has no newer transaction, so its name finds it from the top of the list.
    receipt = database.execute(
        """SELECT note FROM transactions t WHERE (SELECT count(*) FROM receipt_items WHERE transactionId = t.id) >= 6
           AND NOT EXISTS (SELECT 1 FROM transactions newer WHERE newer.note = t.note AND newer.date > t.date)
           ORDER BY date DESC LIMIT 1"""
    ).fetchone()[0]
    database.commit()
    database.close()
    return receipt


# --- the pictures -----------------------------------------------------------------------------------------------

def take_pictures(folder, strings, receipt):
    os.makedirs(folder, exist_ok=True)
    for old in os.listdir(folder):
        os.remove(os.path.join(folder, old))
    picture = lambda name: shot(os.path.join(folder, name + ".png"))

    start_app()
    picture("1_month")

    tap(strings["expense"])
    picture("2_expenses")

    for _ in range(8):
        if find(receipt):
            break
        swipe_up()
    tap(receipt)
    swipe_up()
    picture("3_receipt")
    back()
    back()

    tap(strings["settings"])
    tap(strings["budgeting"])
    picture("4_budgets")
    back()
    tap(strings["planned_transactions"])
    picture("5_planned")
    back()

    swipe_up()
    for name, key in (("6_income_and_expenses", "income_expense"), ("7_top_categories", "top_categories"), ("8_price_comparison", "price_comparison")):
        tap(strings[key], wait=3)
        picture(name)
        back()


def feature_graphic(images, line, font_file):
    """The banner: the app's name and [line] on black, as the icon's background, beside two of the pictures."""
    scale = 2  # Drawn twice as large and scaled down, for smooth corners.
    canvas = Image.new("RGB", (1024 * scale, 500 * scale), "black")
    draw = ImageDraw.Draw(canvas)

    def card(name, x, y, width):
        picture = Image.open(os.path.join(images, "phoneScreenshots", name)).convert("RGB")
        picture = picture.resize((width * scale, picture.height * width * scale // picture.width), Image.LANCZOS)
        # A black edge keeps the two pictures apart where they overlap.
        edge = 6 * scale
        draw.rounded_rectangle((x * scale - edge, y * scale - edge, x * scale + picture.width + edge, y * scale + picture.height + edge),
                               radius=30 * scale, fill="black")
        mask = Image.new("L", picture.size, 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, picture.width - 1, picture.height - 1), radius=24 * scale, fill=255)
        canvas.paste(picture, (x * scale, y * scale), mask)

    card("4_budgets.png", 566, 118, 250)
    card("1_month.png", 716, 56, 250)

    def font(size, weight):
        chosen = ImageFont.truetype(font_file, size * scale)
        chosen.set_variation_by_axes([weight, 100, 0])
        return chosen

    draw.text((72 * scale, 132 * scale), "Ledger", font=font(96, 700), fill="white")
    small = font(34, 400)
    lines = [""]
    for word in line.split():
        longer = (lines[-1] + " " + word).strip()
        if draw.textlength(longer, font=small) <= 440 * scale:
            lines[-1] = longer
        else:
            lines.append(word)
    for index, text in enumerate(lines):
        draw.text((76 * scale, (268 + index * 46) * scale), text, font=small, fill=(196, 199, 210))
    canvas.resize((1024, 500), Image.LANCZOS).save(os.path.join(images, "featureGraphic.png"), optimize=True)


def main():
    now = datetime.now()
    work = tempfile.mkdtemp(prefix="ledger-store-")
    english = labels("values")
    shell("wm size 1080x1920")
    time.sleep(2)
    status_bar(True)
    try:
        shell(f"cmd locale set-app-locales {APP} --locales en-IE")
        shift_demo_data(work, now.date())
        import_demo_data(work, english)
        base = pull_database(work)
        font_file = os.path.join(work, "Roboto-Regular.ttf")
        adb("pull", "/system/fonts/Roboto-Regular.ttf", font_file)
        for tag, (play_locale, strings_folder, column, factor, line) in LANGUAGES.items():
            local = os.path.join(work, tag + ".db")
            receipt = localize(base, local, column, factor, now)
            push_database(local)
            shell(f"cmd locale set-app-locales {APP} --locales {tag}")
            images = os.path.join(ROOT, "fastlane", "metadata", "android", play_locale, "images")
            take_pictures(os.path.join(images, "phoneScreenshots"), labels(strings_folder), receipt)
            feature_graphic(images, line, font_file)
            print(play_locale, "done")
    finally:
        shell(f'cmd locale set-app-locales {APP} --locales ""', check=False)
        status_bar(False)
        shell("wm size reset", check=False)
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()

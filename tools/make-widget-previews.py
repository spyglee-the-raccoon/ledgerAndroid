"""Makes the pictures the widget picker shows (android:previewImage), from the real widgets.

Usage (needs Pillow and adb):  python tools/make-widget-previews.py [emulator serial, default emulator-5554]

Before running, on an emulator with the Pixel launcher, in English and the light theme:
  1. Install the debug build:  ./gradlew installDebug
  2. Add the three widgets to the home screen at their default size. For each of `chart`, `budget`
     and `transactions`:
       adb shell am start -n work.spyglee.ledger/work.spyglee.ladger.MainActivity --es pin_widget chart
     and tap "Add to home screen".

For each of the app's languages the script switches the app to it, fills the widgets with the example
data iOS shows in its widget gallery (`WidgetSnapshot.sample`, through the debug extra `widget_sample`),
takes a screenshot of each home screen page, cuts the widgets out and makes their rounded corners
transparent. The language tags carry a region so that the amounts get that region's currency; English
gets the euro, the currency the app falls back to. The pictures go to `res/drawable[-<language>]-nodpi`.

Run it again whenever the look of a widget changes.
"""
import io
import re
import subprocess
import sys
import time
from pathlib import Path

from PIL import Image, ImageDraw

RES = Path(__file__).resolve().parent.parent / "app" / "src" / "main" / "res"
PACKAGE = "work.spyglee.ledger"
ACTIVITY = f"{PACKAGE}/work.spyglee.ladger.MainActivity"
SERIAL = sys.argv[1] if len(sys.argv) > 1 else "emulator-5554"

# App language (with a region, for the currency) -> resource folder.
LANGUAGES = {"en-IE": "drawable-nodpi", "hr-HR": "drawable-hr-nodpi", "uk-UA": "drawable-uk-nodpi", "pl-PL": "drawable-pl-nodpi"}
# The widgets' names as the launcher reads them out, in English (their labels in the manifest) -> picture name.
WIDGETS = {"This month balance": "chart", "Budgeting": "budget", "Transactions": "transactions"}
HOST_VIEW = "LauncherAppWidgetHostView"
MAX_PAGES = 6
SUPERSAMPLING = 4


def adb(*args, binary=False):
    out = subprocess.run(["adb", "-s", SERIAL, *args], check=True, capture_output=True).stdout
    return out if binary else out.decode("utf-8", "replace")


def shell(*args):
    return adb("shell", *args)


def widgets_on_page():
    """Picture name -> (left, top, right, bottom) of each Ledger widget on the launcher page showing."""
    shell("uiautomator", "dump", "/sdcard/ui.xml")
    found = {}
    for node in re.findall(r"<node [^>]*>", adb("exec-out", "cat", "/sdcard/ui.xml")):
        attributes = dict(re.findall(r'([\w-]+)="([^"]*)"', node))
        name = WIDGETS.get(attributes.get("content-desc", ""))
        if name and attributes.get("class", "").endswith(HOST_VIEW):
            found[name] = tuple(int(n) for n in re.findall(r"\d+", attributes["bounds"]))
    return found


def cut_out(screenshot, bounds):
    """The widget at [bounds], with what is outside its rounded corners made transparent."""
    image = screenshot.crop(bounds)
    width, height = image.size
    background = image.getpixel((width // 2, 6))
    # The corner radius: the first pixel of the top row that already has the widget's background.
    radius = next(x for x in range(width) if image.getpixel((x, 0)) == background) + 1
    # The corners hold only background, so paint them: no wallpaper then shows through the soft edge.
    draw = ImageDraw.Draw(image)
    for x, y in ((0, 0), (width - radius, 0), (0, height - radius), (width - radius, height - radius)):
        draw.rectangle((x, y, x + radius - 1, y + radius - 1), fill=background)
    mask = Image.new("L", (width * SUPERSAMPLING, height * SUPERSAMPLING), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        (0, 0, width * SUPERSAMPLING - 1, height * SUPERSAMPLING - 1), radius=radius * SUPERSAMPLING, fill=255,
    )
    image.putalpha(mask.resize((width, height), Image.LANCZOS))
    return image


def main():
    width, height = (int(n) for n in shell("wm", "size").strip().splitlines()[-1].split(":")[1].strip().split("x"))
    try:
        for language, folder in LANGUAGES.items():
            shell("cmd", "locale", "set-app-locales", PACKAGE, "--locales", language)
            shell("am", "start", "-S", "-n", ACTIVITY, "--ez", "widget_sample", "true")
            time.sleep(8)  # the widgets redraw a moment after the app starts
            for _ in range(2):  # the second press goes to the first page
                shell("input", "keyevent", "KEYCODE_HOME")
                time.sleep(2)
            missing = set(WIDGETS.values())
            for _ in range(MAX_PAGES):
                found = widgets_on_page()
                if found:
                    screenshot = Image.open(io.BytesIO(adb("exec-out", "screencap", "-p", binary=True))).convert("RGB")
                    for name, bounds in found.items():
                        target = RES / folder / f"widget_preview_{name}.png"
                        target.parent.mkdir(exist_ok=True)
                        cut_out(screenshot, bounds).save(target, optimize=True)
                        missing.discard(name)
                        print(f"{language}: {target.relative_to(RES)}")
                if not missing:
                    break
                shell("input", "swipe", str(width * 85 // 100), str(height // 2), str(width * 15 // 100), str(height // 2), "250")
                time.sleep(3)
            if missing:
                sys.exit(f"{language}: not on the home screen: {', '.join(sorted(missing))}. See the steps at the top of this file.")
    finally:
        shell("cmd", "locale", "set-app-locales", PACKAGE, "--locales", "")


if __name__ == "__main__":
    main()

# Releasing Ledger for Android

## 1. Signing key (once)
Google Play signs the app with its own key (Play App Signing); you sign uploads with an **upload key**.
If the upload key is lost it can be reset through Play Console support, but keep it and its passwords
somewhere safe (a password manager) and never commit them.

```sh
keytool -genkeypair -v -keystore ladger-upload.jks -alias ladger-upload -keyalg RSA -keysize 4096 -validity 10000
```

Put the `.jks` file outside the repository or in the project root (`*.jks` is git-ignored), then create
`keystore.properties` in the project root (also git-ignored):

```properties
storeFile=ladger-upload.jks
storePassword=...
keyAlias=ladger-upload
keyPassword=...
```

Without `keystore.properties`, release builds are signed with the debug key: fine for testing on your
own devices, rejected by Google Play.

## 2. Version
`app/build.gradle.kts`:
- `versionName` is the iOS marketing version of the iOS commit Android is synced to (decision D7); currently 1.0.
- `versionCode` is Android's own build number and must go up by one for every upload. iOS keeps its own.

## 3. Build and test
```sh
./gradlew testDebugUnitTest connectedDebugAndroidTest   # with a device or emulator connected
./gradlew bundleRelease                                 # app/build/outputs/bundle/release/app-release.aab
./gradlew assembleRelease                               # an installable APK for a last check on a phone
```
Always try the **release** APK on a phone before uploading: R8 shrinking only happens there. In
particular scan or share a receipt, because ML Kit needs the keep rules in `app/proguard-rules.pro`
(without them every scan fails in release builds only).

Upload the `.aab`: Play delivers only the files a phone needs, about 16 MB for a typical phone (the
universal APK is about 47 MB because it carries the OCR libraries for all four processor types).

## 4. Play Console: Data safety
The app is local-only and has **no INTERNET permission** (libraries that request it have it removed in
`AndroidManifest.xml`; check with `aapt dump permissions` on the APK before each release). So:

- **Does your app collect or share any of the required user data types?** No.
- Data stays with the user: transactions in the app's database, settings in DataStore. Since decision D2,
  Android's backup is on (`res/xml/data_extraction_rules.xml`, `backup_rules.xml`):
  - The database, receipt photos and settings go into the user's Google backup. That only happens when the
    phone can encrypt the backup end to end with its screen lock (Android 9+; Android 8 has no backup).
  - They also move to a new phone with Android's phone-to-phone transfer.
  - The data only goes to the user's own Google account or phone, never to us, so we answer that it isn't
    collected. **Check before submitting** that Play's Data safety help agrees about Android backup.
- Receipt photos and PDFs are read on the device (ML Kit's bundled text recognizer, and Gemini Nano in
  Android's AICore service where available). Since iOS `46702e5` a photo taken with "Scan your receipt" is
  kept with its transaction (a 1600 px JPEG in the app's private `files/receipts`, backed up with the
  database), with the products read from it; nothing is sent to us, so it still isn't "collected".
  Since iOS `1748a53` a shared image or PDF is kept the same way.
- Ledger Pro (decision D1) is bought through Google Play. The app only learns from the Play Store app whether
  the user has an active subscription, keeps that on the phone, and sends nothing anywhere: the app still has no
  INTERNET permission. **Check before submitting** how Play's Data safety help treats purchase history read
  through Play Billing; nothing about it leaves the phone, so we expect "not collected".

## 5. Permissions (for review questions)
| Permission | Why |
|---|---|
| `CAMERA` | Photographing receipts; requested when "Scan your receipt" is tapped. |
| `POST_NOTIFICATIONS` | The optional daily reminder at 20:30, "planned transaction performed" and "budget limit reached"; requested when the reminder is turned on or a plan or budget is saved. |
| `RECEIVE_BOOT_COMPLETED` | Scheduling the reminder again after a restart. |
| `SCHEDULE_EXACT_ALARM` | Recording planned transactions and showing the daily reminder at the time the user set (decision D10). From Android 14 the user allows it in system settings; without it the alarms stay inexact. Not `USE_EXACT_ALARM`, which Play keeps for alarm-clock and calendar apps. No Play declaration is needed for it; see below. |
| `USE_BIOMETRIC` | The optional app lock. |
| `com.android.vending.BILLING` | Ledger Pro, bought through Google Play (decision D1); added by Play Billing. |
| `BIND_SERVICE` (AICore) | Talking to Gemini Nano on the device, if the phone has it. |
| `WAKE_LOCK`, `FOREGROUND_SERVICE` | Not asked for by the app itself: WorkManager adds them, and the widget library (Glance) uses WorkManager to redraw the widgets. The app starts no foreground service and declares no foreground service type. |

**Exact alarms, checked on 16 December 2026.** Google Play's policy "Permissions and APIs that Access Sensitive
Information" (Play Console help, answer 9888170, section "Exact Alarm Permission") restricts `USE_EXACT_ALARM`
only: apps that ask for it are reviewed, must fill in a Play Console declaration, and must be alarm, timer or
calendar apps. For every other use the policy points to `SCHEDULE_EXACT_ALARM`, which is what Ledger declares, and
asks for no declaration, form or review for it. So there is nothing to fill in. Ledger also follows Android's
guidance for that permission: it checks `canScheduleExactAlarms()`, sends the user to the system page, listens for
the change, and falls back to inexact alarms. (Answer 12253906, which this file named before, is Play's deadlines
page and says nothing about exact alarms.) This was read from the policy pages, not seen in Play Console, because
there is no Console account yet; if the upload form does ask about exact alarms, the answer is the row above.

## 6. Store listing assets
- Icon: `app/src/main/ic_launcher-playstore.png` (512 × 512), generated with the launcher icons by
  `tools/make-icons.py` from the iOS icon.
- Texts, screenshots and feature graphic: in `fastlane/metadata/android/<locale>`, for `en-US`, `hr`, `uk` and
  `pl-PL` (Play's names for the four languages). The folder names are the ones fastlane's `supply` reads, so the
  listing can be uploaded with it later; until then, copy them into Play Console by hand.
  - `title.txt` (at most 30 characters), `short_description.txt` (80) and `full_description.txt` (4,000). They are
    drafts: the iOS developer may want them to follow the App Store listing, and Croatian, Ukrainian and Polish
    were written without a native speaker ([translations-to-review.md](translations-to-review.md)).
  - `images/phoneScreenshots`: eight pictures, 1080 × 1920, PNG without transparency. Play takes 2 to 8, and
    wants at least four of this size for its recommendations.
  - `images/featureGraphic.png`: 1024 × 500, the app's name and one line of text beside two of the screenshots.
    It leaves the icon out, because Play asks not to repeat it there.
  - `tools/make-store-screenshots.py` retakes all of it from the real app on an emulator, with iOS's demo data
    moved to today and its names translated (`tools/store-demo-names.tsv`). Hryvnia and złoty amounts are the
    euro amounts times 40 and 4, so they look like real prices. **It deletes the app's data on the emulator.**
    Run it when a screen in the pictures changes.
  - Not made: tablet screenshots, which Play doesn't require.

The pictures in the phone's widget picker are not store assets but part of the app:
`res/drawable*-nodpi/widget_preview_*.png`, one set per language. `tools/make-widget-previews.py` retakes them
from the real widgets on an emulator; its first lines list the steps. Do that when the look of a widget changes.

## 7. Ledger Pro (Google Play Billing)
The subscriptions and their prices live in Play Console (`work.spyglee.ledger.pro.monthly` and `.yearly`, the iOS
product IDs). Play Console only offers subscriptions after a build that contains Play Billing has been uploaded.

- **Licence key.** Play Console → Monetize with Play → Monetization setup → Licensing has the app's public key.
  Put it in `gradle.properties` as `ledger.playLicenseKey=MIIB...`. It isn't secret. The app accepts only
  purchases signed with it.
  - **Release builds without the key** would accept no purchase at all, so they don't build. The exception is
    the first upload to internal testing, which only switches billing on in Play Console: build it with
    `-Pledger.allowMissingLicenseKey=true`, and don't test purchases on it.
  - **Debug builds made with `-Pledger.playBilling=true`** accept purchases without the key, for license
    testers.
- **Debug builds** sell Pro through a stand-in store (`FakeStore`), with the same products and trial. Buying
  succeeds at once and "Manage subscription" cancels. That's for trying the paywall without Play.
- **Testing with Google Play.** Add the tester's Google account under Play Console → Settings → License testing.
  Install a debug build made with `./gradlew installDebug -Pledger.playBilling=true` on a phone signed in with
  that account. License testers can use sideloaded debug builds, and their purchases are free. Test renewals are
  fast: a trial lasts 3 minutes, a month 5 minutes and a year 30, and a subscription ends after six renewals.
- **Before each release**, check the APK's permissions (`aapt dump permissions`). `INTERNET` and
  `ACCESS_NETWORK_STATE` must stay absent. Play Billing's usage logging asks for them, and the manifest removes
  them as for ML Kit.

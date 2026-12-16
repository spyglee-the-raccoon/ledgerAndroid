package work.spyglee.ladger

import android.app.KeyguardManager
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.net.Uri
import android.os.Bundle
import android.util.Log
import android.view.WindowManager
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.biometric.BiometricManager
import androidx.biometric.BiometricManager.Authenticators.BIOMETRIC_WEAK
import androidx.biometric.BiometricManager.Authenticators.DEVICE_CREDENTIAL
import androidx.biometric.BiometricPrompt
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.material3.MaterialTheme
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.core.content.ContextCompat
import androidx.core.content.IntentCompat
import androidx.fragment.app.FragmentActivity
import androidx.glance.appwidget.GlanceAppWidgetManager
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.lifecycleScope
import java.time.Instant
import java.time.ZoneId
import kotlinx.coroutines.launch
import work.spyglee.ladger.domain.WidgetSnapshot
import work.spyglee.ladger.lock.AuthPurpose
import work.spyglee.ladger.reminder.keepShownAmountsOffLockScreen
import work.spyglee.ladger.ui.Authenticator
import work.spyglee.ladger.ui.LadgerNavHost
import work.spyglee.ladger.ui.LocalAppContainer
import work.spyglee.ladger.ui.LocalAuthenticator
import work.spyglee.ladger.ui.lock.LockScreen
import work.spyglee.ladger.ui.theme.LadgerTheme
import work.spyglee.ladger.widget.BudgetWidgetReceiver
import work.spyglee.ladger.widget.MonthChartWidgetReceiver
import work.spyglee.ladger.widget.RecentTransactionsWidgetReceiver

/** A [FragmentActivity] because the system authentication prompt is shown as a fragment. */
class MainActivity : FragmentActivity() {
    private val container by lazy { (application as LadgerApp).container }
    private lateinit var biometricPrompt: BiometricPrompt

    /** Last known value of the app lock setting; false until the setting has loaded. */
    private var appLockOn = false

    /** Locks when the screen turns off, also while the user is in one of the app's own pages (D5). */
    private val screenOffReceiver = object : BroadcastReceiver() {
        override fun onReceive(context: Context, intent: Intent) {
            container.appLock.onScreenOff(appLockOn)
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        // Created here rather than when needed, so a prompt that is open during rotation still reports back.
        biometricPrompt = BiometricPrompt(this, ContextCompat.getMainExecutor(this), AuthenticationCallback())
        // Registered for the activity's whole life, so it also hears the screen turn off while the app is stopped.
        ContextCompat.registerReceiver(
            this, screenOffReceiver, IntentFilter(Intent.ACTION_SCREEN_OFF), ContextCompat.RECEIVER_NOT_EXPORTED
        )
        lifecycleScope.launch {
            container.settings.isAppLockOn.collect { on ->
                appLockOn = on
                // Keeps the app out of screenshots and hides it in Recents, like the iOS blur.
                if (on) {
                    window.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
                } else {
                    window.clearFlags(WindowManager.LayoutParams.FLAG_SECURE)
                }
                // On a cold start the setting loads after onResume, so the first prompt is triggered here.
                if (lifecycle.currentState.isAtLeast(Lifecycle.State.RESUMED)) promptToUnlockIfNeeded()
            }
        }
        handleDebugIntent(intent)
        // Only on a fresh start: after rotation the editor for this receipt is already open. Launchers
        // start app shortcuts in a fresh task, so they arrive here too.
        val sharedReceipt = if (savedInstanceState == null) sharedReceiptUri(intent) else null
        val quickAction = if (savedInstanceState == null) QuickAction.from(intent) else null

        setContent {
            CompositionLocalProvider(
                LocalAppContainer provides container,
                LocalAuthenticator provides Authenticator(::authenticate),
            ) {
                LadgerTheme {
                    val lockOn by container.settings.isAppLockOn.collectAsStateWithLifecycle(initialValue = null)
                    val locked by container.appLock.isLocked.collectAsStateWithLifecycle()
                    var pendingQuickAction by rememberSaveable { mutableStateOf(quickAction) }
                    when (lockOn) {
                        // Shows nothing until the setting has loaded, so locked content never flashes up.
                        null -> Box(Modifier.fillMaxSize().background(MaterialTheme.colorScheme.surface))
                        else -> {
                            val showLock = lockOn == true && locked
                            // The screens stay composed under the lock so navigation survives locking, but are hidden from accessibility services.
                            Box(if (showLock) Modifier.clearAndSetSemantics { } else Modifier) {
                                LadgerNavHost(
                                    sharedReceipt = sharedReceipt,
                                    // Waits for the unlock, as on iOS, so the camera never opens behind the lock screen.
                                    quickAction = pendingQuickAction.takeUnless { showLock },
                                    onQuickActionHandled = { pendingQuickAction = null },
                                )
                            }
                            if (showLock) LockScreen(onUnlock = { authenticate(AuthPurpose.Unlock) })
                        }
                    }
                }
            }
        }
    }

    override fun onDestroy() {
        unregisterReceiver(screenOffReceiver)
        super.onDestroy()
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        handleDebugIntent(intent)
    }

    override fun onStart() {
        super.onStart()
        // Back from one of the app's own pages (a file picker, settings): locks only after a long trip.
        container.appLock.onForeground(appLockOn)
        // Records planned transactions that fell due while the alarm couldn't and checks the budgets
        // (a new month, deleted expenses), as iOS does when the app opens.
        container.applicationScope.launch {
            container.plannedTransactions.recordDue()
            container.budgets.check()
        }
        // Ledger Pro may have been bought, renewed or cancelled meanwhile (D1).
        container.subscriptions.refreshInBackground()
    }

    override fun onResume() {
        super.onResume()
        promptToUnlockIfNeeded()
    }

    override fun onStop() {
        super.onStop()
        if (!isChangingConfigurations) container.appLock.onBackground(appLockOn)
    }

    private fun promptToUnlockIfNeeded() {
        if (container.appLock.shouldPromptOnForeground(appLockOn)) authenticate(AuthPurpose.Unlock)
    }

    /**
     * Asks for a fingerprint, face or the device PIN/pattern/password, like iOS's device owner
     * authentication. Returns false when the device has no screen lock at all.
     */
    private fun authenticate(purpose: AuthPurpose): Boolean {
        val lock = container.appLock
        if (lock.isAuthenticating) return true
        return when (BiometricManager.from(this).canAuthenticate(AUTHENTICATORS)) {
            BiometricManager.BIOMETRIC_SUCCESS -> {
                lock.onAuthenticationStarted(purpose)
                biometricPrompt.authenticate(
                    BiometricPrompt.PromptInfo.Builder()
                        .setTitle(getString(R.string.unlock))
                        .setSubtitle(getString(R.string.unlock_reason))
                        .setAllowedAuthenticators(AUTHENTICATORS)
                        .build()
                )
                true
            }
            BiometricManager.BIOMETRIC_ERROR_NONE_ENROLLED -> {
                // The screen lock was removed after app lock was turned on (which itself needs the
                // old PIN). iOS would stay locked for good; here the app opens, but only once the
                // keyguard confirms there is no secure lock screen at all, since then anyone holding
                // the device can already use it. Any other failure keeps the app locked.
                val deviceSecure = getSystemService(KeyguardManager::class.java)?.isDeviceSecure ?: true
                if (purpose == AuthPurpose.Unlock && !deviceSecure) lock.unlockWithoutCredential()
                false
            }
            else -> false
        }
    }

    private inner class AuthenticationCallback : BiometricPrompt.AuthenticationCallback() {
        override fun onAuthenticationSucceeded(result: BiometricPrompt.AuthenticationResult) {
            val purpose = container.appLock.onAuthenticationFinished(success = true)
            if (purpose is AuthPurpose.SetAppLock) {
                container.applicationScope.launch {
                    container.settings.setAppLockOn(purpose.on)
                    // Notifications posted while the lock was off move off the lock screen too (D5).
                    if (purpose.on) keepShownAmountsOffLockScreen(applicationContext)
                }
            }
        }

        override fun onAuthenticationError(errorCode: Int, errString: CharSequence) {
            container.appLock.onAuthenticationFinished(success = false)
        }
    }

    /** The image or PDF of an ACTION_SEND share; MIME types are filtered in the manifest. */
    private fun sharedReceiptUri(intent: Intent?): Uri? {
        if (intent?.action != Intent.ACTION_SEND) return null
        return IntentCompat.getParcelableExtra(intent, Intent.EXTRA_STREAM, Uri::class.java)
            ?: intent.clipData?.takeIf { it.itemCount > 0 }?.getItemAt(0)?.uri
    }

    /**
     * Debug builds only: `adb shell am start -S -n work.spyglee.ledger/work.spyglee.ladger.MainActivity --ez show_reminder true`.
     * Without `-S` a running app is just brought to the front and the extra never arrives.
     */
    private fun handleDebugIntent(intent: Intent?) {
        if (!BuildConfig.DEBUG || intent == null) return
        if (intent.getBooleanExtra(EXTRA_SHOW_REMINDER, false)) {
            container.applicationScope.launch { container.reminder.show(container.budgets.generalUsage()) }
        }
        // `--ez widget_sample true` fills the widgets with iOS's example data until the app is closed,
        // for the picker's preview pictures (docs/RELEASE.md).
        if (intent.getBooleanExtra(EXTRA_WIDGET_SAMPLE, false)) {
            container.widgetData.showSample(
                WidgetSnapshot.sample(
                    now = Instant.now(),
                    zone = ZoneId.systemDefault(),
                    foodName = getString(R.string.widget_sample_food),
                    eatingOutName = getString(R.string.widget_sample_eating_out),
                ),
            )
        }
        // `--es pin_widget chart|budget|transactions` asks the launcher to add that widget, for testing.
        val receiver = when (intent.getStringExtra(EXTRA_PIN_WIDGET)) {
            "chart" -> MonthChartWidgetReceiver::class.java
            "budget" -> BudgetWidgetReceiver::class.java
            "transactions" -> RecentTransactionsWidgetReceiver::class.java
            else -> null
        }
        if (receiver != null) {
            lifecycleScope.launch {
                val requested = GlanceAppWidgetManager(this@MainActivity).requestPinGlanceAppWidget(receiver)
                Log.d("Widgets", "pin ${receiver.simpleName}: $requested")
            }
        }
    }

    private companion object {
        /** Biometrics or the device credential. BIOMETRIC_WEAK is the only biometric class that combines with DEVICE_CREDENTIAL on Android 8-10. */
        const val AUTHENTICATORS = BIOMETRIC_WEAK or DEVICE_CREDENTIAL
        const val EXTRA_SHOW_REMINDER = "show_reminder"
        const val EXTRA_PIN_WIDGET = "pin_widget"
        const val EXTRA_WIDGET_SAMPLE = "widget_sample"
    }
}

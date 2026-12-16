package work.spyglee.ladger.widget

import java.time.Instant
import java.time.ZoneId
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.map
import work.spyglee.ladger.data.LadgerDatabase
import work.spyglee.ladger.data.SettingsRepository
import work.spyglee.ladger.domain.MonthRange
import work.spyglee.ladger.domain.WidgetSnapshot

/**
 * What a widget shows: the [snapshot], and whether amounts and notes are hidden because the app lock
 * is on (decision D5).
 */
data class WidgetState(val snapshot: WidgetSnapshot, val hideAmounts: Boolean)

/** Builds what the widgets show from the database, and tells when it may have changed. */
class WidgetData(
    private val database: LadgerDatabase,
    private val settings: SettingsRepository,
    private val uncategorizedName: () -> String,
) {
    /** Example data shown instead of the database's while it's set; see [showSample]. */
    private val sample = MutableStateFlow<WidgetSnapshot?>(null)

    /**
     * Fills the widgets with [snapshot] instead of the user's data until the app's process ends, or
     * until it's called with null. Debug builds use it to take the picker's preview pictures.
     */
    fun showSample(snapshot: WidgetSnapshot?) {
        sample.value = snapshot
    }

    suspend fun load(now: Instant = Instant.now(), zone: ZoneId = ZoneId.systemDefault()): WidgetState {
        sample.value?.let { return WidgetState(it, hideAmounts = false) }
        val month = MonthRange.containing(now, zone)
        val snapshot = WidgetSnapshot.make(
            now = now,
            zone = zone,
            monthTransactions = database.transactionDao().getBetween(month.start, month.end),
            recentTransactions = database.transactionDao().getRecent(WidgetSnapshot.RECENT_COUNT),
            budgets = database.budgetDao().getAll(),
            categories = database.categoryDao().getAll(),
            uncategorizedName = uncategorizedName(),
        )
        return WidgetState(snapshot, hideAmounts = settings.isAppLockOn.first())
    }

    /** Emits when anything the widgets show may have changed, starting with the current state. */
    fun changes(): Flow<Unit> =
        combine(database.invalidationTracker.createFlow(*TABLES), settings.isAppLockOn, sample) { _, _, _ -> }

    /** The current state, and a new one after every change. */
    fun observe(): Flow<WidgetState> = changes().map { load() }

    private companion object {
        /** The tables behind the widgets; planned transactions show up once recorded as transactions. */
        val TABLES = arrayOf("transactions", "budgets", "categories")
    }
}

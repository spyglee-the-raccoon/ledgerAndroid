package work.spyglee.ladger.ui.settings

import java.text.Collator
import java.util.Locale
import org.junit.Assert.assertEquals
import org.junit.Test
import work.spyglee.ladger.data.Category

/** The Categories list is in name order, as on iOS since `9235d59`. */
class CategoriesOrderTest {
    private fun names(vararg names: String, language: String = "en") =
        names.mapIndexed { index, name -> Category(id = index + 1L, name = name) }
            .sortedByName(Collator.getInstance(Locale.forLanguageTag(language)))
            .map { it.name }

    @Test
    fun `the order ignores case`() {
        assertEquals(listOf("Bills", "cinema", "Groceries", "rent"), names("rent", "Groceries", "cinema", "Bills"))
    }

    @Test
    fun `letters with marks sort next to their base letter, not after z`() {
        assertEquals(listOf("Auto", "Čaj", "Dom", "Šport", "Zdravlje"), names("Zdravlje", "Šport", "Dom", "Čaj", "Auto"))
    }

    @Test
    fun `the order follows the language`() {
        // Croatian has č as a letter of its own after c; English treats it as a c.
        assertEquals(listOf("Cvijeće", "Čaj"), names("Čaj", "Cvijeće", language = "hr"))
        assertEquals(listOf("Čaj", "Cvijeće"), names("Cvijeće", "Čaj", language = "en"))
    }

    @Test
    fun `categories with the same name keep their order`() {
        val sorted = listOf(Category(id = 2, name = "Gifts"), Category(id = 1, name = "Gifts"), Category(id = 3, name = "Bills"))
            .sortedByName(Collator.getInstance(Locale.ENGLISH))
        assertEquals(listOf(3L, 2L, 1L), sorted.map { it.id })
    }
}

package ai.superflow.android.data

import ai.superflow.android.core.DictationEntry
import ai.superflow.android.core.SuperFlowSettings
import android.app.Application
import androidx.datastore.core.handlers.ReplaceFileCorruptionHandler
import androidx.datastore.preferences.core.PreferenceDataStoreFactory
import androidx.datastore.preferences.core.emptyPreferences
import androidx.room.Room
import androidx.test.core.app.ApplicationProvider
import java.io.File
import kotlin.time.Duration.Companion.days
import kotlin.time.Duration.Companion.seconds
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.cancelAndJoin
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.job
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35], application = Application::class)
class LocalRepositoryTest {
  @get:Rule val folder = TemporaryFolder()

  private val database =
    Room.inMemoryDatabaseBuilder(ApplicationProvider.getApplicationContext(), SuperFlowDatabase::class.java).build()
  private val today = 100.days.inWholeMilliseconds
  private var scope = CoroutineScope(Dispatchers.IO + SupervisorJob())
  private val file by lazy { File(folder.root, "settings.preferences_pb") }

  /** Opens the settings file, as after a new start of the app. */
  private fun open(): LocalRepository {
    runBlocking { scope.coroutineContext.job.cancelAndJoin() }
    scope = CoroutineScope(Dispatchers.IO + SupervisorJob())
    val handler = ReplaceFileCorruptionHandler { emptyPreferences() }
    return LocalRepository(database, PreferenceDataStoreFactory.create(handler, scope = scope) { file }) { today }
  }

  @After
  fun close() {
    runBlocking { scope.coroutineContext.job.cancelAndJoin() }
    database.close()
  }

  private fun test(action: suspend () -> Unit) = runBlocking { withTimeout(20.seconds) { action() } }

  private fun entry(id: String, daysAgo: Int = 0) =
    DictationEntry(id, today - daysAgo.days.inWholeMilliseconds, "Text $id", 2.5f, 0.5f, "en", "tiny")

  private suspend fun LocalRepository.ids() = history.first().map { it.id }

  @Test
  fun theSettingsStartWithTheDefaults() = test { assertEquals(SuperFlowSettings(), open().settings.first()) }

  @Test
  fun everySettingIsStillThereAfterANewStart() = test {
    val changed =
      SuperFlowSettings(
        modelId = "tiny",
        language = "de",
        removeFillers = false,
        spokenPunctuation = false,
        autoStopOnSilence = true,
        floatingBubbleEnabled = true,
        keepDays = null,
        darkTheme = false,
        replacements = mapOf("postgres" to "PostgreSQL"),
        snippets = mapOf("sig" to "Best,\nAlex"),
      )
    open().updateSettings { changed }
    assertEquals(changed, open().settings.first())
  }

  @Test
  fun manyChangesAtOnceAreAllKept() = test {
    val repository = open()
    runBlocking {
      List(20) { async(Dispatchers.Default) { repository.updateSettings { it.copy(modelId = it.modelId + "x") } } }.awaitAll()
    }
    assertEquals("x".repeat(20), repository.settings.first().modelId)
  }

  @Test
  fun aDamagedFileGivesTheDefaults() = test {
    file.writeText("This is not a settings file.")
    assertEquals(SuperFlowSettings(), open().settings.first())
  }

  @Test
  fun theDictionaryAndTheSnippetsAreAlsoInTheSettings() = test {
    val repository = open()
    repository.upsertDictionary(" i phone ", " iPhone ")
    repository.upsertSnippet(" sig ", "Best,\nAlex\n")
    repository.upsertSnippet("  ", "nothing")
    assertEquals(mapOf("i phone" to "iPhone"), repository.dictionary.first())
    assertEquals(mapOf("sig" to "Best,\nAlex\n"), repository.snippets.first())
    assertEquals(repository.dictionary.first(), repository.settings.first().replacements)
    assertEquals(repository.snippets.first(), repository.settings.first().snippets)

    repository.deleteDictionary("i phone")
    repository.deleteSnippet("sig")
    assertEquals(SuperFlowSettings(), repository.settings.first())
  }

  @Test
  fun capitalsDoNotMakeANewWord() = test {
    val repository = open()
    repository.upsertDictionary("postgres", "Postgres")
    repository.upsertDictionary("Postgres", "PostgreSQL")
    assertEquals(mapOf("Postgres" to "PostgreSQL"), repository.dictionary.first())
    repository.deleteDictionary("POSTGRES")
    assertEquals(emptyMap<String, String>(), repository.dictionary.first())
  }

  @Test
  fun theHistoryStartsWithTheNewest() = test {
    val repository = open()
    for (entry in listOf(entry("b", 2), entry("a", 3), entry("c", 1))) repository.addHistory(entry)
    assertEquals(listOf(entry("c", 1), entry("b", 2), entry("a", 3)), repository.history.first())
    repository.deleteHistory("b")
    assertEquals(listOf("c", "a"), repository.ids())
  }

  @Test
  fun oldHistoryIsDeleted() = test {
    val repository = open()
    repository.updateSettings { it.copy(keepDays = null) }
    for (days in listOf(0, 6, 8, 99)) repository.addHistory(entry("$days", days))
    assertEquals(listOf("0", "6", "8", "99"), repository.ids())

    repository.updateSettings { it.copy(keepDays = 30) }
    assertEquals(listOf("0", "6", "8"), repository.ids())
    repository.updateSettings { it.copy(keepDays = 7) }
    assertEquals(listOf("0", "6"), repository.ids())
  }

  @Test
  fun withZeroDaysNothingIsKept() = test {
    val repository = open()
    repository.addHistory(entry("a"))
    repository.updateSettings { it.copy(keepDays = 0) }
    repository.addHistory(entry("b"))
    assertEquals(emptyList<String>(), repository.ids())
  }

  @Test
  fun whatExpiredWhileTheAppWasClosedIsGone() = test {
    database.history().add(HistoryRow(entry("old", 31)))
    database.history().add(HistoryRow(entry("new", 29)))
    assertEquals(listOf("new"), open().ids())
  }
}

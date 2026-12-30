package ai.superflow.android.data

import ai.superflow.android.core.DictationEntry
import ai.superflow.android.core.SuperFlowRepository
import ai.superflow.android.core.SuperFlowSettings
import android.content.Context
import androidx.datastore.core.DataStore
import androidx.datastore.core.handlers.ReplaceFileCorruptionHandler
import androidx.datastore.preferences.core.MutablePreferences
import androidx.datastore.preferences.core.PreferenceDataStoreFactory
import androidx.datastore.preferences.core.Preferences
import androidx.datastore.preferences.core.booleanPreferencesKey
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.core.emptyPreferences
import androidx.datastore.preferences.core.intPreferencesKey
import androidx.datastore.preferences.core.stringPreferencesKey
import androidx.datastore.preferences.preferencesDataStoreFile
import kotlin.time.Duration.Companion.days
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.flow.onStart
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock

/**
 * Keeps the settings, the history, the dictionary and the snippets on this phone.
 *
 * [settings] also contains the dictionary and the snippets, because the text cleanup needs them all.
 */
class LocalRepository(
  private val database: SuperFlowDatabase,
  private val preferences: DataStore<Preferences>,
  private val now: () -> Long = System::currentTimeMillis,
) : SuperFlowRepository {
  private val oneAtATime = Mutex()

  override val dictionary: Flow<Map<String, String>> =
    database.words().dictionary().map { rows -> rows.associate { it.wrong to it.right } }.distinctUntilChanged()

  override val snippets: Flow<Map<String, String>> =
    database.words().snippets().map { rows -> rows.associate { it.trigger to it.expansion } }.distinctUntilChanged()

  override val settings: Flow<SuperFlowSettings> =
    combine(preferences.data, dictionary, snippets) { stored, words, texts ->
        stored.toSettings().copy(replacements = words, snippets = texts)
      }
      .distinctUntilChanged()

  /** The newest entry comes first. */
  override val history: Flow<List<DictationEntry>> =
    database.history().all().map { rows -> rows.map(HistoryRow::toEntry) }.onStart { deleteOldHistory() }

  override suspend fun addHistory(entry: DictationEntry) {
    if (keepDays() == 0) return
    database.history().add(HistoryRow(entry))
    deleteOldHistory()
  }

  override suspend fun deleteHistory(id: String) = database.history().delete(id)

  override suspend fun updateSettings(transform: (SuperFlowSettings) -> SuperFlowSettings) =
    oneAtATime.withLock {
      val before = settings.first()
      val after = transform(before)
      preferences.edit { it.store(after) }
      if (after.replacements != before.replacements) {
        database.words().replaceDictionary(after.replacements.map { (wrong, right) -> DictionaryRow(wrong, right) })
      }
      if (after.snippets != before.snippets) {
        database.words().replaceSnippets(after.snippets.map { (trigger, expansion) -> SnippetRow(trigger, expansion) })
      }
      if (after.keepDays != before.keepDays) deleteOldHistory()
    }

  override suspend fun upsertDictionary(wrong: String, right: String) {
    val word = wrong.trim()
    if (word.isNotEmpty()) database.words().addToDictionary(listOf(DictionaryRow(word, right.trim())))
  }

  override suspend fun deleteDictionary(wrong: String) = database.words().deleteFromDictionary(wrong.trim())

  override suspend fun upsertSnippet(trigger: String, expansion: String) {
    val word = trigger.trim()
    if (word.isNotEmpty()) database.words().addSnippets(listOf(SnippetRow(word, expansion)))
  }

  override suspend fun deleteSnippet(trigger: String) = database.words().deleteSnippet(trigger.trim())

  private suspend fun keepDays(): Int? = preferences.data.first().toSettings().keepDays

  private suspend fun deleteOldHistory() {
    val days = keepDays() ?: return
    // With 0, nothing may stay, not even an entry of this moment.
    val oldest = if (days == 0) Long.MAX_VALUE else now() - days.days.inWholeMilliseconds
    database.history().deleteOlderThan(oldest)
  }

  companion object {
    /** Opens the files of the app. Two at once would damage them, so call this once for the whole app. */
    fun open(context: Context): LocalRepository =
      LocalRepository(
        SuperFlowDatabase.open(context),
        PreferenceDataStoreFactory.create(
          // A damaged file must not keep the keyboard from opening. The settings start again.
          corruptionHandler = ReplaceFileCorruptionHandler { emptyPreferences() },
          produceFile = { context.preferencesDataStoreFile("settings") },
        ),
      )
  }
}

private val MODEL_ID = stringPreferencesKey("model_id")
private val LANGUAGE = stringPreferencesKey("language")
private val REMOVE_FILLERS = booleanPreferencesKey("remove_fillers")
private val SPOKEN_PUNCTUATION = booleanPreferencesKey("spoken_punctuation")
private val AUTO_STOP = booleanPreferencesKey("auto_stop_on_silence")
private val FLOATING_BUBBLE = booleanPreferencesKey("floating_bubble")
private val KEEP_DAYS = intPreferencesKey("keep_days")
private val DARK_THEME = booleanPreferencesKey("dark_theme")
private const val FOREVER = -1 // A stored setting cannot be null.

private fun Preferences.toSettings(): SuperFlowSettings {
  val start = SuperFlowSettings()
  return SuperFlowSettings(
    modelId = this[MODEL_ID] ?: start.modelId,
    language = this[LANGUAGE] ?: start.language,
    removeFillers = this[REMOVE_FILLERS] ?: start.removeFillers,
    spokenPunctuation = this[SPOKEN_PUNCTUATION] ?: start.spokenPunctuation,
    autoStopOnSilence = this[AUTO_STOP] ?: start.autoStopOnSilence,
    floatingBubbleEnabled = this[FLOATING_BUBBLE] ?: start.floatingBubbleEnabled,
    keepDays = if (KEEP_DAYS in this) this[KEEP_DAYS].takeIf { it != FOREVER } else start.keepDays,
    darkTheme = this[DARK_THEME] ?: start.darkTheme,
  )
}

private fun MutablePreferences.store(settings: SuperFlowSettings) {
  this[MODEL_ID] = settings.modelId
  this[LANGUAGE] = settings.language
  this[REMOVE_FILLERS] = settings.removeFillers
  this[SPOKEN_PUNCTUATION] = settings.spokenPunctuation
  this[AUTO_STOP] = settings.autoStopOnSilence
  this[FLOATING_BUBBLE] = settings.floatingBubbleEnabled
  this[KEEP_DAYS] = settings.keepDays ?: FOREVER
  this[DARK_THEME] = settings.darkTheme
}

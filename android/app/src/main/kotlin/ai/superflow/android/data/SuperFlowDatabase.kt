package ai.superflow.android.data

import ai.superflow.android.core.DictationEntry
import android.content.Context
import androidx.room.ColumnInfo
import androidx.room.Dao
import androidx.room.Database
import androidx.room.Entity
import androidx.room.Insert
import androidx.room.OnConflictStrategy
import androidx.room.PrimaryKey
import androidx.room.Query
import androidx.room.Room
import androidx.room.RoomDatabase
import androidx.room.Transaction
import kotlinx.coroutines.flow.Flow

@Entity(tableName = "history")
data class HistoryRow(
  @PrimaryKey val id: String,
  @ColumnInfo(index = true) val timestampMs: Long,
  val text: String,
  val durationSeconds: Float,
  val elapsedSeconds: Float,
  val language: String,
  val modelId: String,
) {
  constructor(entry: DictationEntry) : this(
    entry.id,
    entry.timestampMs,
    entry.text,
    entry.durationSeconds,
    entry.elapsedSeconds,
    entry.language,
    entry.modelId,
  )

  fun toEntry() = DictationEntry(id, timestampMs, text, durationSeconds, elapsedSeconds, language, modelId)
}

/** A word that the model gets wrong, and what to write in its place. "postgres" and "Postgres" are one. */
@Entity(tableName = "dictionary")
data class DictionaryRow(
  @PrimaryKey @ColumnInfo(collate = ColumnInfo.NOCASE) val wrong: String,
  val right: String,
)

/** Something short to say, and the longer text to write in its place. */
@Entity(tableName = "snippets")
data class SnippetRow(
  @PrimaryKey @ColumnInfo(collate = ColumnInfo.NOCASE) val trigger: String,
  val expansion: String,
)

@Dao
interface HistoryDao {
  @Query("SELECT * FROM history ORDER BY timestampMs DESC, rowid DESC")
  fun all(): Flow<List<HistoryRow>>

  @Insert(onConflict = OnConflictStrategy.REPLACE)
  suspend fun add(row: HistoryRow)

  @Query("DELETE FROM history WHERE id = :id")
  suspend fun delete(id: String)

  @Query("DELETE FROM history WHERE timestampMs < :timestampMs")
  suspend fun deleteOlderThan(timestampMs: Long)
}

@Dao
interface WordsDao {
  @Query("SELECT * FROM dictionary ORDER BY wrong")
  fun dictionary(): Flow<List<DictionaryRow>>

  @Insert(onConflict = OnConflictStrategy.REPLACE)
  suspend fun addToDictionary(rows: List<DictionaryRow>)

  @Query("DELETE FROM dictionary WHERE wrong = :wrong")
  suspend fun deleteFromDictionary(wrong: String)

  @Query("DELETE FROM dictionary")
  suspend fun clearDictionary()

  @Transaction
  suspend fun replaceDictionary(rows: List<DictionaryRow>) {
    clearDictionary()
    addToDictionary(rows)
  }

  @Query("SELECT * FROM snippets ORDER BY `trigger`")
  fun snippets(): Flow<List<SnippetRow>>

  @Insert(onConflict = OnConflictStrategy.REPLACE)
  suspend fun addSnippets(rows: List<SnippetRow>)

  @Query("DELETE FROM snippets WHERE `trigger` = :trigger")
  suspend fun deleteSnippet(trigger: String)

  @Query("DELETE FROM snippets")
  suspend fun clearSnippets()

  @Transaction
  suspend fun replaceSnippets(rows: List<SnippetRow>) {
    clearSnippets()
    addSnippets(rows)
  }
}

/**
 * What the user has said and taught SuperFlow. It never leaves the phone.
 *
 * After a change to a table, raise [version] and add a migration. The build writes each version to
 * `app/schemas`, so a test can check the migration. Never let Room delete the data in its place.
 */
@Database(entities = [HistoryRow::class, DictionaryRow::class, SnippetRow::class], version = 1)
abstract class SuperFlowDatabase : RoomDatabase() {
  abstract fun history(): HistoryDao

  abstract fun words(): WordsDao

  companion object {
    /** Opens the database. Only one may be open, so call this once for the whole app. */
    fun open(context: Context): SuperFlowDatabase =
      Room.databaseBuilder(context, SuperFlowDatabase::class.java, "superflow.db").build()
  }
}

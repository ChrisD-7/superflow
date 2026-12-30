package ai.superflow.android.core

import org.junit.Assert.assertEquals
import org.junit.Test

/** Mirrors `tests/test_text.py`. Cleaning up must never damage a normal sentence. */
class TextCleanerTest {
  private val cleaner = DefaultTextCleaner()

  // The desktop app starts with spoken punctuation off, and its tests expect that.
  private val desktop = SuperFlowSettings(spokenPunctuation = false)

  private fun clean(heard: String, language: String = "en", settings: SuperFlowSettings = desktop) =
    cleaner.clean(heard, settings, language)

  private fun withSnippets(vararg snippets: Pair<String, String>) = desktop.copy(snippets = mapOf(*snippets))

  private fun withWords(vararg words: Pair<String, String>) = desktop.copy(replacements = mapOf(*words))

  @Test
  fun goodTextStaysAsItIs() {
    listOf(
        "en" to "It costs 3.5 dollars.",
        "en" to "Visit github.com today, e.g. the docs.",
        "en" to "Install node.js first.",
        "en" to "Ah, I see. The iPhone is here.",
        "en" to "The Victorian period was long.",
        "en" to "Hmm, that is a well-known uh-oh moment.",
        "de" to "Wir treffen uns um acht Uhr.",
        "pt" to "Eu quero um livro.",
        "" to "Wir treffen uns um acht Uhr.", // The language is not known.
        "" to "Eu quero um livro.",
        "it" to "Ho visto i ragazzi.",
        "ja" to "今日はいい天気です",
        "ar" to "مرحبا بالعالم",
        "fr" to "Il est là, n'est-ce pas ?",
        "en" to "It costs .5 percent more.",
      )
      .forEach { (language, sentence) -> assertEquals(sentence, clean(sentence, language)) }
  }

  @Test
  fun fillersAreRemoved() {
    listOf(
        Triple("en", "um hello uh world", "Hello world."),
        Triple("en", "Yes. Um, the thing is ready.", "Yes. The thing is ready."),
        Triple("en", "Uhm, it works, um.", "It works."),
        Triple("de", "Ähm, wir gehen um acht, äh, los.", "Wir gehen um acht, los."),
        Triple("fr", "Euh, je pense.", "Je pense."),
        Triple("", "Uh, eu quero um livro.", "Eu quero um livro."),
        Triple("en", "um", ""),
        Triple("en", "  ", ""),
      )
      .forEach { (language, heard, written) -> assertEquals(written, clean(heard, language)) }
  }

  @Test
  fun fillersStayIfTheUserWantsThem() {
    assertEquals("Um, hello.", clean("Um, hello.", settings = desktop.copy(removeFillers = false)))
  }

  @Test
  fun modelsThatOnlyWriteSmallLettersGetSentences() {
    assertEquals(
      "Hello world. I think I'm late, see node.js.",
      clean("hello world. i think i'm late, see node.js"),
    )
    assertEquals("Ho visto i ragazzi.", clean("ho visto i ragazzi", "it"))
  }

  @Test
  fun spokenPunctuationBecomesMarks() {
    listOf(
        "hello comma how are you question mark new line thanks" to "Hello, how are you?\nThanks.",
        "Hello, comma, how are you? Question mark." to "Hello, how are you?",
        "Hello. New paragraph. How are you?" to "Hello.\n\nHow are you?",
        "Please send me the file period" to "Please send me the file.",
        "Send the file, period. Then call me." to "Send the file. Then call me.",
        "The Victorian period was long period" to "The Victorian period was long.",
        "A new line of products, and a comma." to "A new line of products, and a comma.",
        "Over a period of time." to "Over a period of time.",
        "Three things colon one semicolon two" to "Three things: one; two",
        "wow exclamation point new line new line bye" to "Wow!\n\nBye.",
        "the 1990s full stop next" to "The 1990s. Next.",
      )
      .forEach { (heard, written) ->
        assertEquals(written, clean(heard, settings = desktop.copy(spokenPunctuation = true)))
      }
  }

  @Test
  fun spokenPunctuationIsEnglishOnly() {
    val settings = desktop.copy(spokenPunctuation = true)
    assertEquals("Das Comma period", clean("Das Comma period", "de", settings))
  }

  @Test
  fun dictionaryWordsKeepTheirOwnCapitals() {
    val words =
      withWords("i phone" to "iPhone", "postgres" to "PostgreSQL", "c++" to "C++", "super  flow" to "SuperFlow")
    assertEquals("iPhone is here.", clean("i phone is here", settings = words))
    assertEquals(
      "Use PostgreSQL, C++ and SuperFlow.",
      clean("Use Postgres, c++ and Super Flow.", settings = words),
    )
    assertEquals("Postgresql.", clean("postgresql", settings = words)) // Not inside of another word.
  }

  @Test
  fun dictionaryWorksWithoutSpacesBetweenWords() {
    val words = withWords("スーパーフロー" to "SuperFlow")
    assertEquals("私はSuperFlowが好き", clean("私はスーパーフローが好き", "ja", words))
  }

  @Test
  fun aSnippetAloneIsWrittenExactly() {
    val snippets = withSnippets("my email" to "a@example.com", "sig" to "Best,\nAlex", "um" to "Universal Music")
    for (heard in listOf("my email", "My email.", " My  Email! ")) {
      assertEquals("a@example.com", clean(heard, settings = snippets))
    }
    assertEquals("Best,\nAlex", clean("Sig.", settings = snippets))
    assertEquals("Universal Music", clean("um", settings = snippets))
  }

  @Test
  fun snippetsInsideASentence() {
    val snippets =
      withSnippets("my email" to "a@example.com", "cal" to "https://short", "cal link" to "https://cal.example/30m")
    listOf(
        "reach me at my email please" to "Reach me at a@example.com please.",
        "book via cal link" to "Book via https://cal.example/30m",
        "Reach me at My Email, please." to "Reach me at a@example.com, please.",
        "Book via cal link." to "Book via https://cal.example/30m.",
        "This is typical." to "This is typical.",
      )
      .forEach { (heard, written) -> assertEquals(written, clean(heard, settings = snippets)) }
  }

  @Test
  fun specialCharactersInWordsAreWrittenAsTheyAre() {
    assertEquals("""C:\new\1""", clean("path", settings = withSnippets("path" to """C:\new\1""")))
    assertEquals(
      """Use \g<0>\1 $1 now.""",
      clean("use path now", settings = withWords("path" to """\g<0>\1 $1""")),
    )
  }

  // Below: only on Android, or where Java and Python differ.

  @Test
  fun theContractTakesTheLanguageFromTheSettings() {
    val contract: TextCleaner = cleaner
    assertEquals("Hello.", contract.clean("um hello", SuperFlowSettings(language = "en")))
    assertEquals("Eu quero um livro.", contract.clean("eu quero um livro", SuperFlowSettings(language = "auto")))
  }

  @Test
  fun lettersOutsideOfAsciiArePartOfAWord() {
    assertEquals("Écoute.", clean("écoute", "fr"))
    assertEquals("Caféum bar.", clean("Caféum bar."))
    assertEquals("Der Rückruf.", clean("Der Rückruf.", "de", withWords("ruf" to "RUF")))
    assertEquals("Das ÜBER hier.", clean("Das Über hier.", "de", withWords("über" to "ÜBER")))
  }

  @Test
  fun unusualSpacesAreSpaces() {
    assertEquals("Hello world.", clean("hello\u00a0\u3000world\u2028"))
  }
}

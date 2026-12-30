package ai.superflow.android.core

/**
 * Turns what the speech model heard into the text that is written. Port of `superflow/text.py`.
 *
 * The rule is to do as little as possible. Good speech models already write capitals and
 * punctuation, and every extra rule can damage a normal sentence.
 */
class DefaultTextCleaner : TextCleaner {
  /** Uses the language from the settings. "auto" means that nobody knows the language. */
  override fun clean(raw: String, settings: SuperFlowSettings): String =
    clean(raw, settings, settings.language)

  /**
   * Returns the text to write.
   *
   * [language] is a code such as "en", or "" or "auto" if nobody knows. The dictionary and the
   * snippets come last, so no other rule can change what the user chose.
   */
  fun clean(raw: String, settings: SuperFlowSettings, language: String): String {
    val known = if (language == "auto") "" else language
    val heard = collapseSpaces(raw)
    val snippets = settings.snippets.entries.associate { (spoken, written) -> key(spoken) to written }
    snippets[key(heard)]?.let { return it }

    var text = heard
    val modelWritesSentences = text != text.lowercase()
    if (settings.spokenPunctuation && (known == "" || known == "en")) {
      text = COMMAND.replace(text) { writeMark(it, heard) }
    }
    if (settings.removeFillers) text = removeFillers(text, known)
    if (text != heard) text = GAPS.replace(text, "").trim(' ') // Left behind by the removed words.
    text = AFTER_SENTENCE_START.replace(text) { it.groupValues[1] + it.groupValues[2].uppercase() }
    if (!modelWritesSentences) text = writeSentences(text, known, snippets.keys)
    text = capitalizeFirst(text)

    val words = settings.replacements.entries.associate { (spoken, written) -> key(spoken) to written } + snippets - ""
    if (words.isEmpty()) return text
    val longestFirst = words.keys.sortedByDescending { it.codePointCount(0, it.length) }
    return Regex(longestFirst.joinToString("|", transform = ::pattern), RegexOption.IGNORE_CASE)
      .replace(text) { words[key(it.value)] ?: it.value }
  }

  /** Turns a spoken command into its mark, unless it is a normal word here. */
  private fun writeMark(found: MatchResult, text: String): String {
    val (before, spokenName) = found.destructured
    val name = collapseSpaces(spokenName.lowercase())
    val nameStart = found.range.first + before.length
    val wordsBefore = WORDS.findAll(text.substring(0, nameStart).lowercase()).map { it.value }.toList().takeLast(2)
    val follows = text.substring(found.range.last + 1)
    if (wordsBefore.lastOrNull() in POINTING_WORDS) return found.value
    if (name == "period") {
      // "the Victorian period was long"
      val isNoun = follows.firstOrNull()?.isLowerCase() == true && wordsBefore.any { it in POINTING_WORDS }
      if (isNoun || OF.find(follows)?.range?.first == 0) return found.value
    }
    LINES[name]?.let { return before.trim(::isSpace) + it + CAPITAL_NEXT }
    // The model often writes a mark of its own next to the spoken one. Only one may stay.
    val mark = MARKS.getValue(name)
    return mark + (if (mark in SENTENCE_ENDS) CAPITAL_NEXT else "") + " "
  }

  private fun removeFillers(text: String, language: String): String =
    (FILLERS[language] ?: ANY_LANGUAGE_FILLERS).replace(text) {
      if (it.groupValues[1].first().isUpperCase()) CAPITAL_NEXT else ""
    }

  /** Adds capitals and a full stop, for models that only write small letters. */
  private fun writeSentences(heard: String, language: String, snippets: Set<String>): String {
    var text = SENTENCE_START.replace(heard) { it.groupValues[1] + it.groupValues[2].uppercase() }
    if (language == "en") text = LONELY_I.replace(text, "I")
    val last = if (text.isEmpty()) "" else text.substring(text.offsetByCodePoints(text.length, -1))
    val endsWithALetter = last.lowercase() != last.uppercase() // Not so in Japanese, for example.
    val small = text.lowercase()
    return if (endsWithALetter && snippets.none(small::endsWith)) "$text." else text
  }

  private fun capitalizeFirst(text: String): String {
    if (text.isEmpty()) return text
    val end = text.offsetByCodePoints(0, 1)
    return text.substring(0, end).uppercase() + text.substring(end)
  }

  private companion object {
    // Android and the JVM disagree about what \w, \s and \b mean outside of ASCII. These classes
    // spell out what Python means by them, so that the unit tests also hold on a phone.
    const val WORD = """\p{L}\p{N}_"""
    const val SPACE = """\x09-\x0d\x1c-\x20\u0085\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000"""

    /** Marks where a sentence starts, until the letter after it is known. */
    const val CAPITAL_NEXT = "\u0000"
    const val SENTENCE_ENDS = ".?!"

    // Sounds that are not words. A sound may only be on a language's list if it is never
    // a word in that language: "um" means "around" in German and "a" in Portuguese.
    val ANY_LANGUAGE_FILLERS = fillers("uh+m*|e+hm+|um{2,}")
    val FILLERS =
      mapOf(
        "en" to fillers("uh+m*|e+hm+|um+|erm+"),
        "de" to fillers("uh+m*|e+hm+|[äö]h+m*"),
        "fr" to fillers("e+uh+|h+e+u+m*"),
        "nl" to fillers("uh+m*|e+hm*"),
      )

    val LINES = linkedMapOf("new line" to "\n", "new paragraph" to "\n\n")
    val MARKS =
      linkedMapOf(
        "comma" to ",",
        "colon" to ":",
        "semicolon" to ";",
        "period" to ".",
        "full stop" to ".",
        "question mark" to "?",
        "exclamation mark" to "!",
        "exclamation point" to "!",
      )

    // "The period was long" is not a command, and neither is "a new line of products".
    val POINTING_WORDS =
      setOf(
        "a", "an", "the", "this", "that", "these", "those", "each", "every", "any", "some", "no",
        "my", "your", "his", "her", "its", "our", "their",
      )

    val COMMAND =
      Regex(
        "([$SPACE,.;:?!]*)(?<![$WORD])(" +
          (LINES.keys + MARKS.keys).joinToString("|").replace(" ", "[$SPACE]+") +
          ")(?![$WORD])[$SPACE,.;:?!]*",
        RegexOption.IGNORE_CASE,
      )
    val GAPS = Regex("[ ,]+(?=[.?!](?:[$SPACE]|\\z))| +(?=[,;:](?:[$SPACE]|\\z)|\\n)|(?<=\\n) +")
    val AFTER_SENTENCE_START = Regex("\\x00([$SPACE]*)([$WORD]?)")
    val SENTENCE_START = Regex("([.?!][$SPACE]+)([$WORD])")
    val LONELY_I = Regex("(?<![$WORD.])i(?=['’$SPACE]|\\z)")
    val WORDS = Regex("[$WORD']+")
    val OF = Regex("of(?![$WORD])")
    val SPACES = Regex("[$SPACE]+")
    val WRITTEN_WITHOUT_SPACES = Regex("""[\u0e00-\u0eff\u3040-\u30ff\u3400-\u9fff]""") // Thai, Lao, Japanese, Chinese

    fun fillers(sounds: String) =
      Regex("(?<![$WORD'’-])($sounds)(?![$WORD'’-])[$SPACE,…]*", RegexOption.IGNORE_CASE)

    fun isSpace(char: Char): Boolean = SPACES.matches(char.toString())

    fun collapseSpaces(text: String): String = SPACES.replace(text, " ").trim(' ')

    /** Returns a phrase in the form used to compare it: small letters, no marks around it. */
    fun key(text: String): String = collapseSpaces(text.lowercase()).trim { it in " .,;:?!…。、" }

    /** Returns a search pattern that finds a phrase, but not inside of another word. */
    fun pattern(phrase: String): String {
      val pattern = phrase.split(' ').joinToString("[$SPACE]+", transform = Regex::escape)
      return if (WRITTEN_WITHOUT_SPACES.containsMatchIn(phrase)) pattern else "(?<![$WORD])$pattern(?![$WORD])"
    }
  }
}

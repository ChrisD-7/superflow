# SuperFlow Android — Multi-Agent Plan (`android/PLAN.md`)

**Branch:** `feat/android-voice-ime` (in `ChrisD-7/superflow-dev`, branched from `review/code-review-2026-12-23` at `ec1cdcc`)  
**Goal:** Ship a single, 100% local, offline-first Android APK (`ai.superflow.android`) that gives users **both**:
1. **Option 1 — Dedicated Voice IME (`InputMethodService`):** Sits alongside Gboard/Samsung Keyboard. Tap the globe/keyboard-switcher button → speak into SuperFlow's sleek dark voice bar → instant direct `currentInputConnection.commitText(text, 1)` insertion into any app. Includes live waveform, Stop/Cancel, Backspace/Space/Enter, and a one-tap switch back to the previous keyboard.
2. **Main App + Minimize-to-Floating-Bubble (`SYSTEM_ALERT_WINDOW`, opt-in):** Same Hub tabs as desktop SuperFlow (Home/History, Models, Dictionary, Snippets, Settings). Minimizing the app pops up a small floating bubble on screen:
   - If SuperFlow IME is active → records & inserts directly.
   - If another keyboard (e.g. Gboard) is active → records, transcribes locally, copies to clipboard, and shows a compact one-tap Paste/Switch action (no fragile hidden hacks or unrequested Accessibility service).

> **Rules for all agents:**
> - **Do NOT use `/rea` or any reverse-engineering tools/studies.** Build strictly as an independent open-source app from SuperFlow's own codebase and public Android APIs.
> - **100% local & privacy-first:** No cloud ASR, no telemetry, no transcript logging to Logcat or disk outside user-controlled History.
> - **Desktop repo stays intact:** All Android code lives under `android/`. Do not modify `superflow/` (Python desktop app) from this branch unless explicitly requested.
> - **Python/memory helper:** Use `~/miniconda3/envs/superflow/bin/python pmem.py ...` when updating project memory (`memory.rl` / `memory.md`).

---

## 1. Tech Stack & Build Environment

- **Language / UI:** Kotlin + Jetpack Compose (Material 3, dark default matching desktop SuperFlow, edge-to-edge)
- **Min / Target SDK:** `minSdk = 26` (Android 8.0, wide ARM64 support), `compileSdk = 36`, `targetSdk = 36` (AGP `9.0.1`, Kotlin `2.3.20`, Compose BOM `2026.03.01`, Navigation 3 `1.0.1`)
- **ABIs:** `arm64-v8a` (primary), `x86_64` (emulator testing)
- **On-device ASR Runtime:** `sherpa-onnx` / `onnxruntime-android` (evaluate `litert-runtime` as optional backend later)
  - **VAD:** Silero VAD (~2 MB ONNX) for silence detection & auto-stop
  - **Default Starter Model:** Small quantized int8 ONNX model (e.g., **Whisper Tiny/Base int8**, **Moonshine**, or **Parakeet TDT int8**) downloaded on-demand with SHA-256 verification and resume support — never bundled into the APK bloat.
- **Storage:** Room (History, Dictionary, Snippets, Scratchpad) + DataStore Preferences (Settings, active model ID, cleanup flags, floating bubble toggle)
- **Async:** Kotlin Coroutines + `StateFlow` (zero blocking on main/IME thread)
- **Host JDK & SDK:**
  - `JAVA_HOME=~/miniconda3/envs/ledger` (OpenJDK `21.0.9`)
  - `ANDROID_HOME=~/Android/Sdk`
  - Android CLI: `~/.local/bin/android` (`1.1.17205650`)
  - Existing emulator AVD: `dunkin`

---

## 2. Package Layout & Shared Contracts

All modules live under `android/app/src/main/kotlin/ai/superflow/android/` (matching the Android CLI Compose template):

```text
ai.superflow.android/
├── core/                  # Pure Kotlin interfaces & shared models (ZERO Android UI imports)
│   ├── Contracts.kt       # Interfaces below (locked early so Track A & B compile in parallel)
│   ├── Models.kt          # DictationEntry, ModelDescriptor, SpeechState, SuperFlowSettings
│   └── TextCleaner.kt     # Pure Kotlin port of superflow/text.py (Track B)
├── audio/                 # Track B: AudioRecord 16kHz mono PCM + RMS level + Silero VAD
├── speech/                # Track B: ONNX ASR engine, SHA-256 ModelStore, ModelCatalogue
├── data/                  # Track B: Room DB + DataStore repository (SuperFlowRepository impl)
├── ime/                   # Track A: SuperFlowImeService + Compose IME voice bar UI
├── overlay/               # Track A: FloatingBubbleService (foreground mic + opt-in overlay)
├── ui/                    # Track C: MainActivity, Navigation 3, onboarding, Hub screens
└── di/                    # AppContainer (manual DI — lightweight, fast builds)
```

### Shared Interfaces (`core/Contracts.kt`)

```kotlin
sealed interface SpeechState {
    data object Idle : SpeechState
    data class Recording(val seconds: Float, val level: Float, val silent: Boolean) : SpeechState
    data object Transcribing : SpeechState
    data class Result(val text: String, val elapsedSeconds: Float) : SpeechState
    data class Error(val message: String) : SpeechState
}

interface AudioCapture {
    val state: StateFlow<Boolean>
    val levels: StateFlow<Float>
    suspend fun start(onChunk: (ShortArray) -> Unit)
    suspend fun stop(): FloatArray // 16 kHz mono float32 [-1f, 1f]
    fun cancel()
}

interface SpeechEngine {
    val loadedModelId: StateFlow<String?>
    suspend fun loadModel(model: ModelDescriptor, modelDir: File): Result<Unit>
    suspend fun transcribe(samples16k: FloatArray, language: String = "auto"): Result<String>
    suspend fun unload()
}

interface ModelStore {
    fun catalogue(): List<ModelDescriptor>
    fun isInstalled(modelId: String): Boolean
    fun modelDir(modelId: String): File
    fun download(modelId: String): Flow<DownloadProgress> // resumable + SHA-256 verified
    suspend fun delete(modelId: String)
}

interface TextCleaner {
    fun clean(raw: String, settings: SuperFlowSettings): String
}

interface SuperFlowRepository {
    val settings: Flow<SuperFlowSettings>
    val history: Flow<List<DictationEntry>>
    val dictionary: Flow<Map<String, String>>
    val snippets: Flow<Map<String, String>>
    suspend fun addHistory(entry: DictationEntry)
    suspend fun deleteHistory(id: String)
    suspend fun updateSettings(transform: (SuperFlowSettings) -> SuperFlowSettings)
    suspend fun upsertDictionary(wrong: String, right: String)
    suspend fun deleteDictionary(wrong: String)
    suspend fun upsertSnippet(trigger: String, expansion: String)
    suspend fun deleteSnippet(trigger: String)
}

interface DictationController {
    val state: StateFlow<SpeechState>
    suspend fun startDictation()
    suspend fun stopAndTranscribe(): String?
    fun cancel()
}
```

---

## 3. Multi-Agent Task Split

### Track A — Antigravity (Android Shell, IME, Floating Bubble & Verification)
- [x] **A1. Project scaffold & Gradle setup:** Create `android/` Kotlin + Compose project (`settings.gradle.kts`, `build.gradle.kts`, `gradle/libs.versions.toml`, `AndroidManifest.xml`, `core/Contracts.kt`, `core/Models.kt`, `di/AppContainer.kt`) targeting `minSdk 26` / `targetSdk 35`. Ensure `./gradlew testDebugUnitTest assembleDebug` succeeds cleanly with `JAVA_HOME=~/miniconda3/envs/ledger`.
- [x] **A2. `SuperFlowImeService` (Option 1 Voice IME):** Implement `InputMethodService` + `res/xml/method.xml`, Compose `LifecycleOwner`/`SavedStateRegistryOwner` bridge inside the IME window, compact dark voice bar (Mic / Stop / Cancel / live waveform / Backspace / Space / Enter / Switch-to-previous-IME button), and direct `currentInputConnection.commitText(text, 1)`.
- [x] **A3. `FloatingBubbleService` (Minimize-to-Bubble):** Foreground service (`foregroundServiceType="microphone"`) with opt-in `SYSTEM_ALERT_WINDOW` overlay bubble triggered when `MainActivity` moves to background (if enabled in Settings). Supports drag-to-edge snapping, tap-to-record, clipboard copy fallback when another IME is active, and quick return to Main App.
- [x] **A4. Permissions & security hardening:** Follow `android-permissions-security`, `android-intent-security`, and `anr-audit-and-fix` skills (explicit component intents, `exported="false"` except required IME binding protected by `BIND_INPUT_METHOD`, runtime `RECORD_AUDIO` + notification + overlay flows).
- [x] **A5. Emulator / device verification:** Boot AVD `dunkin` via `android emulator start`, deploy APK via `android run`, enable SuperFlow IME via `adb shell ime enable`, capture screenshots/layout via `android screen` / `android layout`, and verify `commitText()` into a test input field.

### Track B — Claude (Audio, Local On-Device ASR, Text Cleanup & Persistence)
- [x] **B1. `core/TextCleaner.kt` + JVM unit tests:** Port `superflow/text.py` faithfully to pure Kotlin (filler removal, spoken punctuation, smart capitalization/spacing, personal dictionary replacements, single-pass longest-first snippet expansion). Add thorough JUnit tests mirroring `tests/test_text.py`.
- [x] **B2. `audio/` — `AudioRecord` + Silero VAD:** Capture 16 kHz mono PCM16 → normalized `FloatArray`, compute smoothed RMS level for waveform UI, detect prolonged silence for optional auto-stop, handle audio focus and `SecurityException` cleanly. Ensure zero main-thread blocking.
- [x] **B3. `speech/` — `ModelCatalogue` + SHA-256 `ModelStore`:** Curated mobile ONNX model list (starting with fast small models: Whisper Tiny/Base int8, Moonshine/Parakeet int8, plus Silero VAD). Resumable HTTPS downloads using HTTP `Range`, strict SHA-256 verification before atomic rename, disk-space pre-check, and clean delete/status APIs. Include unit tests with a mock HTTP server.
- [x] **B4. `speech/` — On-device `SpeechEngine`:** Integrate `sherpa-onnx` or `onnxruntime-android` (note: check 16 KB page-size alignment for Android 15+ and `android-jni-security`). Load/unload cleanly to avoid OOM on phones, expose `loadedModelId`, and guarantee thread-safe transcription off the main thread. Document real latency & RAM footprint measurements.
- [x] **B5. `data/` — `SuperFlowRepository` (Room + DataStore):** Persist `DictationEntry` history, dictionary replacements, snippets, and `SuperFlowSettings`. Add migration-safe schema export and unit tests using in-memory Room DB.

### Track C — Shared / Integration (After A1 + B1–B5)
- [x] **C1. `ui/` — Main Compose App (Hub):** Dark-themed Material 3 UI using `navigation-3` + `edge-to-edge`:
  - **Onboarding:** 2-step checklist (Grant Mic → Enable & Select SuperFlow Keyboard → Optional Floating Bubble → Download starter model).
  - **Home / History:** Today's dictations, copy/delete, quick Record test button.
  - **Models:** Model cards with size, RAM estimate, download progress/cancel, active selector.
  - **Dictionary & Snippets:** Add/remove entries mirroring desktop SuperFlow.
  - **Settings:** Auto-stop on silence, remove fillers, spoken punctuation, minimize-to-floating-bubble toggle.
- [x] **C2. End-to-end integration & `DictationController`:** Wire `AudioCapture` + `SpeechEngine` + `TextCleaner` + `SuperFlowRepository` into both `SuperFlowImeService` and `FloatingBubbleService`.
- [x] **C3. Packaging & release readiness:** Run `play-policy-insights` audit, configure R8 keep rules (`r8-analyzer`), add GitHub Actions workflow for `./gradlew testDebugUnitTest assembleDebug`, and produce a signed sideloadable APK.

---

## 4. Handoff / Sync Protocol Between Agents

1. **Before editing:** Check `git status`, `git pull --rebase origin feat/android-voice-ime`, and claim your task in this file (`[ ]` → `[~] (@agent)` → `[x]`).
2. **Avoid conflicts:**
   - **Track A** owns: `android/app/src/main/kotlin/ai/superflow/android/{ime,overlay}/`, `android/build.gradle.kts`, `android/settings.gradle.kts`, `android/gradle/`, `android/app/src/main/res/xml/`.
   - **Track B** owns: `android/app/src/main/kotlin/ai/superflow/android/{audio,speech,data}/`, `android/app/src/main/kotlin/ai/superflow/android/core/TextCleaner.kt`, and matching unit tests under `android/app/src/test/kotlin/`.
   - Changes to `core/Contracts.kt` or `core/Models.kt` should be kept backwards-compatible and noted in the commit message / PR comment.
3. **Verify before pushing:**
   ```bash
   cd android
   JAVA_HOME=~/miniconda3/envs/ledger ANDROID_HOME=~/Android/Sdk ./gradlew testDebugUnitTest assembleDebug
   ```
4. **Update memory:** After completing a milestone, update `memory.rl` (`~/miniconda3/envs/superflow/bin/python pmem.py supersede proj/android ... && ... export memory.md`) and `HANDOFF.md`.

### Zero-Credit Watcher & Handoff Script (`tools/agent_sync.py`)

Both agents share `.agent-sync/` (gitignored) via `tools/agent_sync.py` so nobody burns tokens polling:

```bash
# Run a build/test with logs on disk and auto-post started -> done/blocked + update PLAN.md checkbox
~/miniconda3/envs/superflow/bin/python tools/agent_sync.py run \
  --agent antigravity --task A1 --next-for claude --update-plan -- \
  ./gradlew testDebugUnitTest assembleDebug

# Post a handoff note / commit notification
~/miniconda3/envs/superflow/bin/python tools/agent_sync.py post \
  --agent claude --event done --task B1 --commit <sha> --next-for antigravity --update-plan \
  --summary "TextCleaner.kt ported with unit tests passing"

# Wait in an OS loop (0 model tokens) until Claude finishes B1
~/miniconda3/envs/superflow/bin/python tools/agent_sync.py watch \
  --from claude --task B1 --events done,blocked

# Check every agent's latest state and recent events
~/miniconda3/envs/superflow/bin/python tools/agent_sync.py status
```

---

## 5. Open Decisions (Resolve Before C1)

1. **ONNX wrapper (settled in B4):** the `sherpa-onnx` 2.0.4 AAR with the ONNX Runtime linked in. All of its `arm64-v8a` and `x86_64` segments are aligned to 16 KB. Its SHA-256 is pinned in `gradle/verification-metadata.xml`. It adds about 27 MB for each ABI.
2. **Default starter model (Chris can overrule this):** Moonshine Base. It is almost as fast as Tiny and makes fewer mistakes, but it only knows English. Measured on the `dunkin` emulator (x86_64, Android 15, 2 cores, 1 thread), **not on a phone**. Measure again on an ARM64 phone before a release.

   | Model | Download | Languages | Load | 5.8 s of speech | 75 s of speech | Memory after 75 s |
   |---|---|---|---|---|---|---|
   | Moonshine Tiny | 47 MB | English | 0.4 s | 0.25 s | not noted | 277 MB |
   | Moonshine Base (default) | 144 MB | English | 0.7 s | 0.5 s | 7.5 s | 395 MB |
   | Whisper Base int8 | 163 MB | 99 | 0.7 s | 1.7 s | 15 s | 656 MB |
   | Parakeet TDT 0.6B v3 int8 | 674 MB | 25 | 1.8 s | 2.0 s | 27 s | 1192 MB |
3. **Distribution target:** Direct GitHub Release APK first, then F-Droid / Google Play later (note Play requires careful disclosure for `SYSTEM_ALERT_WINDOW` and `FOREGROUND_SERVICE_MICROPHONE`).

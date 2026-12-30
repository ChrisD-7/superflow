package ai.superflow.android.di

import android.content.Context
import ai.superflow.android.core.AudioCapture
import ai.superflow.android.core.DictationController
import ai.superflow.android.core.ModelStore
import ai.superflow.android.core.SpeechEngine
import ai.superflow.android.core.SuperFlowRepository
import ai.superflow.android.core.TextCleaner

/**
 * Lightweight manual DI container shared by MainActivity, SuperFlowImeService,
 * and FloatingBubbleService. Track B implementations plug in here once ready.
 */
class AppContainer(
  val appContext: Context,
  val audioCapture: AudioCapture? = null,
  val speechEngine: SpeechEngine? = null,
  val modelStore: ModelStore? = null,
  val textCleaner: TextCleaner? = null,
  val repository: SuperFlowRepository? = null,
  val dictationController: DictationController? = null,
)

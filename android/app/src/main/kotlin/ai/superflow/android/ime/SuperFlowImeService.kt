package ai.superflow.android.ime

import android.content.Intent
import android.inputmethodservice.InputMethodService
import android.os.Build
import android.text.InputType
import android.view.KeyEvent
import android.view.View
import android.view.inputmethod.EditorInfo
import android.widget.Toast
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.platform.ComposeView
import androidx.compose.ui.platform.ViewCompositionStrategy
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleOwner
import androidx.lifecycle.LifecycleRegistry
import androidx.lifecycle.ViewModelStore
import androidx.lifecycle.ViewModelStoreOwner
import androidx.lifecycle.setViewTreeLifecycleOwner
import androidx.lifecycle.setViewTreeViewModelStoreOwner
import androidx.savedstate.SavedStateRegistry
import androidx.savedstate.SavedStateRegistryController
import androidx.savedstate.SavedStateRegistryOwner
import androidx.savedstate.setViewTreeSavedStateRegistryOwner
import ai.superflow.android.MainActivity
import ai.superflow.android.SuperFlowApplication
import ai.superflow.android.core.SpeechState
import ai.superflow.android.core.SuperFlowSettings
import ai.superflow.android.ui.theme.SuperFlowTheme
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch

/**
 * Option 1: Dedicated offline Voice IME that sits alongside Gboard/system keyboards.
 * Calls [android.view.inputmethod.InputConnection.commitText] directly for reliable
 * Unicode insertion into any app without fragile accessibility hacks.
 */
class SuperFlowImeService :
  InputMethodService(),
  LifecycleOwner,
  ViewModelStoreOwner,
  SavedStateRegistryOwner {

  private val lifecycleRegistry = LifecycleRegistry(this)
  private val savedStateController = SavedStateRegistryController.create(this)
  override val viewModelStore = ViewModelStore()
  override val lifecycle: Lifecycle get() = lifecycleRegistry
  override val savedStateRegistry: SavedStateRegistry get() = savedStateController.savedStateRegistry

  private val serviceScope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)

  override fun onCreate() {
    super.onCreate()
    savedStateController.performRestore(null)
    lifecycleRegistry.handleLifecycleEvent(Lifecycle.Event.ON_CREATE)
    lifecycleRegistry.handleLifecycleEvent(Lifecycle.Event.ON_START)
    lifecycleRegistry.handleLifecycleEvent(Lifecycle.Event.ON_RESUME)
  }

  override fun onCreateInputView(): View {
    val container = (application as SuperFlowApplication).container
    val controller = requireNotNull(container.dictationController) { "DictationController missing" }
    val repository = requireNotNull(container.repository) { "SuperFlowRepository missing" }
    val modelStore = container.modelStore

    window?.window?.decorView?.let { decor ->
      decor.setViewTreeLifecycleOwner(this)
      decor.setViewTreeViewModelStoreOwner(this)
      decor.setViewTreeSavedStateRegistryOwner(this)
    }

    return ComposeView(this).apply {
      setViewCompositionStrategy(ViewCompositionStrategy.DisposeOnViewTreeLifecycleDestroyed)
      setViewTreeLifecycleOwner(this@SuperFlowImeService)
      setViewTreeViewModelStoreOwner(this@SuperFlowImeService)
      setViewTreeSavedStateRegistryOwner(this@SuperFlowImeService)
      setContent {
        val speechState by controller.state.collectAsState()
        val settings by repository.settings.collectAsState(initial = SuperFlowSettings())
        val modelName = modelStore?.catalogue()?.firstOrNull { it.id == settings.modelId }?.name
          ?: settings.modelId

        SuperFlowTheme(darkTheme = settings.darkTheme) {
          VoiceImeBar(
            state = speechState,
            modelName = modelName,
            onToggleRecord = {
              serviceScope.launch {
                if (controller.state.value is SpeechState.Recording) {
                  val text = controller.stopAndTranscribe(saveToHistory = !isPrivateField(currentInputEditorInfo))
                  if (!text.isNullOrEmpty()) {
                    currentInputConnection?.commitText(text, 1)
                  }
                } else if (controller.state.value !is SpeechState.Transcribing) {
                  if (isPasswordField(currentInputEditorInfo)) {
                    Toast.makeText(
                      this@SuperFlowImeService,
                      "Voice typing is disabled in password fields",
                      Toast.LENGTH_SHORT,
                    ).show()
                  } else {
                    controller.startDictation()
                  }
                }
              }
            },
            onCancel = { controller.cancel() },
            onBackspace = { currentInputConnection?.deleteSurroundingText(1, 0) },
            onSpace = { currentInputConnection?.commitText(" ", 1) },
            onEnter = {
              val ic = currentInputConnection ?: return@VoiceImeBar
              val info = currentInputEditorInfo
              val isMultiline = info != null && (info.inputType and InputType.TYPE_TEXT_FLAG_MULTI_LINE) != 0
              val action = (info?.imeOptions ?: 0) and EditorInfo.IME_MASK_ACTION
              val noEnterAction = ((info?.imeOptions ?: 0) and EditorInfo.IME_FLAG_NO_ENTER_ACTION) != 0
              if (info != null && !isMultiline && !noEnterAction && action in HANDLED_IME_ACTIONS) {
                ic.performEditorAction(action)
              } else {
                ic.sendKeyEvent(KeyEvent(KeyEvent.ACTION_DOWN, KeyEvent.KEYCODE_ENTER))
                ic.sendKeyEvent(KeyEvent(KeyEvent.ACTION_UP, KeyEvent.KEYCODE_ENTER))
              }
            },
            onSwitchKeyboard = {
              val switched = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
                switchToPreviousInputMethod()
              } else {
                false
              }
              if (!switched) {
                PermissionsHelper.showImePicker(this@SuperFlowImeService)
              }
            },
            onOpenHub = {
              val intent = Intent(this@SuperFlowImeService, MainActivity::class.java).apply {
                addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)
              }
              startActivity(intent)
            },
          )
        }
      }
    }
  }

  override fun onWindowHidden() {
    (application as? SuperFlowApplication)?.container?.dictationController?.cancel()
    super.onWindowHidden()
  }

  override fun onDestroy() {
    (application as? SuperFlowApplication)?.container?.dictationController?.cancel()
    serviceScope.cancel()
    lifecycleRegistry.handleLifecycleEvent(Lifecycle.Event.ON_PAUSE)
    lifecycleRegistry.handleLifecycleEvent(Lifecycle.Event.ON_STOP)
    lifecycleRegistry.handleLifecycleEvent(Lifecycle.Event.ON_DESTROY)
    viewModelStore.clear()
    super.onDestroy()
  }

  companion object {
    private val HANDLED_IME_ACTIONS = setOf(
      EditorInfo.IME_ACTION_SEND,
      EditorInfo.IME_ACTION_SEARCH,
      EditorInfo.IME_ACTION_GO,
      EditorInfo.IME_ACTION_DONE,
      EditorInfo.IME_ACTION_NEXT,
    )

    private fun isPasswordField(info: EditorInfo?): Boolean {
      if (info == null) return false
      val inputClass = info.inputType and InputType.TYPE_MASK_CLASS
      val variation = info.inputType and InputType.TYPE_MASK_VARIATION
      if (inputClass == InputType.TYPE_CLASS_TEXT) {
        return variation == InputType.TYPE_TEXT_VARIATION_PASSWORD ||
          variation == InputType.TYPE_TEXT_VARIATION_WEB_PASSWORD ||
          variation == InputType.TYPE_TEXT_VARIATION_VISIBLE_PASSWORD
      }
      if (inputClass == InputType.TYPE_CLASS_NUMBER) {
        return variation == InputType.TYPE_NUMBER_VARIATION_PASSWORD
      }
      return false
    }

    private fun isPrivateField(info: EditorInfo?): Boolean =
      isPasswordField(info) ||
        ((info?.imeOptions ?: 0) and EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING) != 0
  }
}

package ai.superflow.android.ui.main

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import ai.superflow.android.core.DictationEntry
import ai.superflow.android.core.DownloadProgress
import ai.superflow.android.core.ModelDescriptor
import ai.superflow.android.core.ModelStore
import ai.superflow.android.core.SuperFlowRepository
import ai.superflow.android.core.SuperFlowSettings
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.stateIn
import kotlinx.coroutines.launch

data class HubUiState(
  val settings: SuperFlowSettings = SuperFlowSettings(),
  val history: List<DictationEntry> = emptyList(),
  val models: List<ModelDescriptor> = emptyList(),
  val installedModelIds: Set<String> = emptySet(),
  val downloads: Map<String, DownloadProgress> = emptyMap(),
)

class MainScreenViewModel(
  private val repository: SuperFlowRepository,
  private val modelStore: ModelStore?,
  private val downloadsFlow: StateFlow<Map<String, DownloadProgress>> = MutableStateFlow(emptyMap()),
) : ViewModel() {
  private val models = modelStore?.catalogue().orEmpty()
  private val installRefresh = MutableStateFlow(0)

  val uiState: StateFlow<HubUiState> = combine(
    repository.settings,
    repository.history,
    downloadsFlow,
    installRefresh,
  ) { settings, history, downloads, _ ->
    HubUiState(
      settings = settings,
      history = history,
      models = models,
      installedModelIds = models.filter { modelStore?.isInstalled(it.id) == true }.map { it.id }.toSet(),
      downloads = downloads,
    )
  }.stateIn(
    scope = viewModelScope,
    started = SharingStarted.WhileSubscribed(5_000),
    initialValue = HubUiState(models = models),
  )

  fun refreshInstalledModels() {
    installRefresh.value++
  }

  fun deleteModel(modelId: String) {
    viewModelScope.launch {
      modelStore?.delete(modelId)
      installRefresh.value++
    }
  }

  fun selectModel(modelId: String) {
    viewModelScope.launch {
      repository.updateSettings { it.copy(modelId = modelId) }
    }
  }

  fun toggleRemoveFillers(enabled: Boolean) {
    viewModelScope.launch {
      repository.updateSettings { it.copy(removeFillers = enabled) }
    }
  }

  fun toggleSpokenPunctuation(enabled: Boolean) {
    viewModelScope.launch {
      repository.updateSettings { it.copy(spokenPunctuation = enabled) }
    }
  }

  fun toggleAutoStop(enabled: Boolean) {
    viewModelScope.launch {
      repository.updateSettings { it.copy(autoStopOnSilence = enabled) }
    }
  }

  fun toggleFloatingBubble(enabled: Boolean) {
    viewModelScope.launch {
      repository.updateSettings { it.copy(floatingBubbleEnabled = enabled) }
    }
  }

  fun toggleDarkTheme(enabled: Boolean) {
    viewModelScope.launch {
      repository.updateSettings { it.copy(darkTheme = enabled) }
    }
  }

  fun deleteHistory(id: String) {
    viewModelScope.launch {
      repository.deleteHistory(id)
    }
  }

  fun addReplacement(wrong: String, right: String) {
    viewModelScope.launch {
      repository.upsertDictionary(wrong, right)
    }
  }

  fun deleteReplacement(wrong: String) {
    viewModelScope.launch {
      repository.deleteDictionary(wrong)
    }
  }

  fun addSnippet(trigger: String, expansion: String) {
    viewModelScope.launch {
      repository.upsertSnippet(trigger, expansion)
    }
  }

  fun deleteSnippet(trigger: String) {
    viewModelScope.launch {
      repository.deleteSnippet(trigger)
    }
  }
}

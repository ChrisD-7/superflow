package ai.superflow.android.ui.main

import android.Manifest
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.widget.Toast
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Book
import androidx.compose.material.icons.rounded.ContentCopy
import androidx.compose.material.icons.rounded.Delete
import androidx.compose.material.icons.rounded.Home
import androidx.compose.material.icons.rounded.Memory
import androidx.compose.material.icons.rounded.Settings
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.Switch
import androidx.compose.material3.SwitchDefaults
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.viewmodel.compose.viewModel
import androidx.navigation3.runtime.NavKey
import ai.superflow.android.R
import ai.superflow.android.SuperFlowApplication
import ai.superflow.android.core.DictationEntry
import ai.superflow.android.core.DownloadProgress
import ai.superflow.android.core.ModelDescriptor
import ai.superflow.android.ime.PermissionsHelper
import ai.superflow.android.overlay.FloatingBubbleService
import ai.superflow.android.speech.ModelCatalogue
import ai.superflow.android.ui.theme.SfColors
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

private enum class HubTab(val label: String, val icon: ImageVector) {
  HOME("Home", Icons.Rounded.Home),
  MODELS("Models", Icons.Rounded.Memory),
  DICTIONARY("Words", Icons.Rounded.Book),
  SETTINGS("Settings", Icons.Rounded.Settings),
}

/**
 * Tight, monochrome-ink Hub matching the desktop SuperFlow app (`superflow/web/styles.css`).
 * Flat hairline-divided sheets, compact spacing, zero bloated card clutter.
 */
@Composable
fun MainScreen(
  onItemClick: (NavKey) -> Unit = {},
) {
  val context = LocalContext.current
  val app = context.applicationContext as SuperFlowApplication
  val repository = requireNotNull(app.container.repository)
  val vm: MainScreenViewModel = viewModel {
    MainScreenViewModel(repository, app.container.modelStore, app.downloads)
  }
  val state by vm.uiState.collectAsState()
  var currentTab by remember { mutableStateOf(HubTab.HOME) }
  var refreshTick by remember { mutableStateOf(0) }

  val lifecycleOwner = LocalLifecycleOwner.current
  DisposableEffect(lifecycleOwner) {
    val observer = LifecycleEventObserver { _, event ->
      if (event == Lifecycle.Event.ON_RESUME) refreshTick++
    }
    lifecycleOwner.lifecycle.addObserver(observer)
    onDispose { lifecycleOwner.lifecycle.removeObserver(observer) }
  }

  val micPermissionLauncher = rememberLauncherForActivityResult(
    contract = ActivityResultContracts.RequestPermission(),
  ) { refreshTick++ }

  val hasMic = remember(refreshTick) { PermissionsHelper.hasMicPermission(context) }
  val imeEnabled = remember(refreshTick) { PermissionsHelper.isImeEnabled(context) }
  val imeSelected = remember(refreshTick) { PermissionsHelper.isImeSelected(context) }
  val hasOverlay = remember(refreshTick) { PermissionsHelper.canDrawOverlays(context) }
  val activeModel = state.models.firstOrNull { it.id == state.settings.modelId }
    ?: state.models.firstOrNull { it.id in state.installedModelIds }
    ?: state.models.firstOrNull { it.recommended }
  val c = SfColors

  Column(
    modifier = Modifier
      .fillMaxSize()
      .background(c.frame)
      .statusBarsPadding(),
  ) {
    // Compact desktop-style header bar
    Row(
      modifier = Modifier
        .fillMaxWidth()
        .height(48.dp)
        .padding(horizontal = 16.dp),
      verticalAlignment = Alignment.CenterVertically,
      horizontalArrangement = Arrangement.SpaceBetween,
    ) {
      Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        Box(
          modifier = Modifier
            .size(22.dp)
            .clip(RoundedCornerShape(6.dp))
            .background(c.btnPrimaryBg),
          contentAlignment = Alignment.Center,
        ) {
          Icon(
            painter = painterResource(R.drawable.ic_superflow_mark),
            contentDescription = null,
            tint = c.btnPrimaryText,
            modifier = Modifier.size(16.dp),
          )
        }
        Text(
          text = "SuperFlow",
          fontSize = 15.sp,
          fontWeight = FontWeight.SemiBold,
          color = c.textPrimary,
        )
      }
      val statusText = when {
        activeModel == null -> "No model"
        activeModel.id in state.installedModelIds -> activeModel.name
        else -> "${activeModel.name} · not downloaded"
      }
      Text(
        text = statusText,
        fontSize = 12.sp,
        color = c.textMuted,
        maxLines = 1,
        overflow = TextOverflow.Ellipsis,
        modifier = Modifier
          .padding(start = 12.dp)
          .clickable { currentTab = HubTab.MODELS },
      )
    }
    HorizontalDivider(thickness = 1.dp, color = c.border)

    // Scrollable content area
    Box(
      modifier = Modifier
        .weight(1f)
        .fillMaxWidth(),
    ) {
      when (currentTab) {
        HubTab.HOME -> HomeTab(
          history = state.history,
          hasMic = hasMic,
          imeEnabled = imeEnabled,
          imeSelected = imeSelected,
          onRequestMic = { micPermissionLauncher.launch(Manifest.permission.RECORD_AUDIO) },
          onEnableIme = { PermissionsHelper.openImeSettings(context) },
          onSelectIme = { PermissionsHelper.showImePicker(context) },
          onCopy = { copyToClipboard(context, it) },
          onDelete = vm::deleteHistory,
        )
        HubTab.MODELS -> ModelsTab(
          models = state.models,
          activeModelId = state.settings.modelId,
          installedIds = state.installedModelIds,
          downloads = state.downloads,
          onSelect = vm::selectModel,
          onDownload = { app.startModelDownload(it) },
          onCancel = { app.cancelModelDownload(it) },
          onDelete = vm::deleteModel,
        )
        HubTab.DICTIONARY -> DictionaryTab(
          replacements = state.settings.replacements,
          snippets = state.settings.snippets,
          onAddReplacement = vm::addReplacement,
          onDeleteReplacement = vm::deleteReplacement,
          onAddSnippet = vm::addSnippet,
          onDeleteSnippet = vm::deleteSnippet,
        )
        HubTab.SETTINGS -> SettingsTab(
          removeFillers = state.settings.removeFillers,
          spokenPunctuation = state.settings.spokenPunctuation,
          autoStopOnSilence = state.settings.autoStopOnSilence,
          floatingBubbleEnabled = state.settings.floatingBubbleEnabled,
          darkTheme = state.settings.darkTheme,
          hasOverlayPermission = hasOverlay,
          onToggleFillers = vm::toggleRemoveFillers,
          onTogglePunctuation = vm::toggleSpokenPunctuation,
          onToggleAutoStop = vm::toggleAutoStop,
          onToggleDarkTheme = vm::toggleDarkTheme,
          onToggleBubble = { enabled ->
            if (enabled && !hasOverlay) {
              PermissionsHelper.openOverlaySettings(context)
            } else {
              vm.toggleFloatingBubble(enabled)
              if (!enabled) FloatingBubbleService.stop(context)
            }
          },
          onRequestOverlay = { PermissionsHelper.openOverlaySettings(context) },
        )
      }
    }

    // Tight flat bottom navigation bar (no bulky M3 pill indicator)
    HorizontalDivider(thickness = 1.dp, color = c.border)
    Row(
      modifier = Modifier
        .fillMaxWidth()
        .background(c.sheet)
        .navigationBarsPadding()
        .height(54.dp),
      verticalAlignment = Alignment.CenterVertically,
    ) {
      HubTab.entries.forEach { tab ->
        val selected = currentTab == tab
        Column(
          modifier = Modifier
            .weight(1f)
            .fillMaxSize()
            .clickable { currentTab = tab },
          horizontalAlignment = Alignment.CenterHorizontally,
          verticalArrangement = Arrangement.Center,
        ) {
          Icon(
            imageVector = tab.icon,
            contentDescription = tab.label,
            tint = if (selected) c.textPrimary else c.textMuted,
            modifier = Modifier.size(18.dp),
          )
          Spacer(modifier = Modifier.height(2.dp))
          Text(
            text = tab.label,
            fontSize = 11.sp,
            fontWeight = if (selected) FontWeight.Medium else FontWeight.Normal,
            color = if (selected) c.textPrimary else c.textMuted,
          )
        }
      }
    }
  }
}

@Composable
private fun Sheet(
  modifier: Modifier = Modifier,
  content: @Composable ColumnScope.() -> Unit,
) {
  val c = SfColors
  Column(
    modifier = modifier
      .fillMaxWidth()
      .clip(RoundedCornerShape(8.dp))
      .background(c.sheet)
      .border(1.dp, c.border, RoundedCornerShape(8.dp)),
    content = content,
  )
}

@Composable
private fun SectionLabel(text: String) {
  Text(
    text = text,
    fontSize = 11.5.sp,
    fontWeight = FontWeight.Medium,
    color = SfColors.textMuted,
    letterSpacing = 0.2.sp,
  )
}

@Composable
private fun CompactButton(
  label: String,
  onClick: () -> Unit,
  primary: Boolean = false,
  enabled: Boolean = true,
) {
  val c = SfColors
  val bg = when {
    !enabled -> c.soft
    primary -> c.btnPrimaryBg
    else -> c.sheet
  }
  val fg = when {
    !enabled -> c.textMuted
    primary -> c.btnPrimaryText
    else -> c.textPrimary
  }
  Box(
    modifier = Modifier
      .clip(RoundedCornerShape(6.dp))
      .background(bg)
      .border(1.dp, if (primary && enabled) bg else c.borderSubtle, RoundedCornerShape(6.dp))
      .clickable(enabled = enabled, onClick = onClick)
      .padding(horizontal = 11.dp, vertical = 6.dp),
    contentAlignment = Alignment.Center,
  ) {
    Text(
      text = label,
      fontSize = 12.sp,
      fontWeight = FontWeight.Medium,
      color = fg,
    )
  }
}

@Composable
private fun MinimalInput(
  value: String,
  onValueChange: (String) -> Unit,
  placeholder: String,
  modifier: Modifier = Modifier,
  singleLine: Boolean = true,
) {
  val c = SfColors
  Box(
    modifier = modifier
      .clip(RoundedCornerShape(6.dp))
      .background(c.soft)
      .border(1.dp, c.borderSubtle, RoundedCornerShape(6.dp))
      .padding(horizontal = 10.dp, vertical = 9.dp),
  ) {
    if (value.isEmpty()) {
      Text(placeholder, fontSize = 13.sp, color = c.textMuted)
    }
    BasicTextField(
      value = value,
      onValueChange = onValueChange,
      singleLine = singleLine,
      textStyle = TextStyle(fontSize = 13.sp, color = c.textPrimary),
      cursorBrush = SolidColor(c.textPrimary),
      modifier = Modifier.fillMaxWidth(),
    )
  }
}

@Composable
private fun HomeTab(
  history: List<DictationEntry>,
  hasMic: Boolean,
  imeEnabled: Boolean,
  imeSelected: Boolean,
  onRequestMic: () -> Unit,
  onEnableIme: () -> Unit,
  onSelectIme: () -> Unit,
  onCopy: (String) -> Unit,
  onDelete: (String) -> Unit,
) {
  val c = SfColors
  var testInput by remember { mutableStateOf("") }
  val timeFormat = remember { SimpleDateFormat("h:mm a", Locale.getDefault()) }

  val pendingStep = when {
    !hasMic -> Triple("Allow microphone access", "Allow", onRequestMic)
    !imeEnabled -> Triple("Enable SuperFlow Voice keyboard", "Settings", onEnableIme)
    !imeSelected -> Triple("Switch keyboard to SuperFlow Voice", "Switch", onSelectIme)
    else -> null
  }

  LazyColumn(
    modifier = Modifier
      .fillMaxSize()
      .padding(horizontal = 14.dp),
    verticalArrangement = Arrangement.spacedBy(12.dp),
  ) {
    item { Spacer(modifier = Modifier.height(2.dp)) }

    if (pendingStep != null) {
      item {
        Sheet {
          Row(
            modifier = Modifier
              .fillMaxWidth()
              .padding(horizontal = 12.dp, vertical = 10.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.SpaceBetween,
          ) {
            Column(modifier = Modifier.weight(1f)) {
              Text("Setup", fontSize = 11.sp, color = c.textMuted)
              Text(pendingStep.first, fontSize = 13.sp, fontWeight = FontWeight.Medium, color = c.textPrimary)
            }
            Spacer(modifier = Modifier.width(10.dp))
            CompactButton(label = pendingStep.second, onClick = pendingStep.third, primary = true)
          }
        }
      }
    }

    item {
      Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        SectionLabel("Scratchpad / Test")
        MinimalInput(
          value = testInput,
          onValueChange = { testInput = it },
          placeholder = "Tap here and switch to SuperFlow Voice",
          singleLine = false,
          modifier = Modifier.fillMaxWidth(),
        )
      }
    }

    item {
      Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        SectionLabel("Dictations")
        Sheet {
          if (history.isEmpty()) {
            Text(
              text = "No dictations yet.",
              fontSize = 13.sp,
              color = c.textMuted,
              modifier = Modifier.padding(horizontal = 12.dp, vertical = 14.dp),
            )
          } else {
            history.forEachIndexed { index, entry ->
              if (index > 0) HorizontalDivider(thickness = 1.dp, color = c.border)
              Row(
                modifier = Modifier
                  .fillMaxWidth()
                  .padding(start = 12.dp, end = 4.dp, top = 9.dp, bottom = 9.dp),
                verticalAlignment = Alignment.Top,
              ) {
                Column(modifier = Modifier.weight(1f)) {
                  Text(
                    text = entry.text,
                    fontSize = 13.5.sp,
                    color = c.textPrimary,
                    lineHeight = 19.sp,
                  )
                  Spacer(modifier = Modifier.height(2.dp))
                  Text(
                    text = "${timeFormat.format(Date(entry.timestampMs))} · ${entry.modelId}",
                    fontSize = 11.sp,
                    color = c.textMuted,
                  )
                }
                IconButton(onClick = { onCopy(entry.text) }, modifier = Modifier.size(32.dp)) {
                  Icon(
                    Icons.Rounded.ContentCopy,
                    contentDescription = "Copy",
                    tint = c.textMuted,
                    modifier = Modifier.size(15.dp),
                  )
                }
                IconButton(onClick = { onDelete(entry.id) }, modifier = Modifier.size(32.dp)) {
                  Icon(
                    Icons.Rounded.Delete,
                    contentDescription = "Delete",
                    tint = c.textMuted,
                    modifier = Modifier.size(15.dp),
                  )
                }
              }
            }
          }
        }
      }
    }

    item { Spacer(modifier = Modifier.height(10.dp)) }
  }
}

@Composable
private fun ModelsTab(
  models: List<ModelDescriptor>,
  activeModelId: String,
  installedIds: Set<String>,
  downloads: Map<String, DownloadProgress>,
  onSelect: (String) -> Unit,
  onDownload: (String) -> Unit,
  onCancel: (String) -> Unit,
  onDelete: (String) -> Unit,
) {
  val c = SfColors
  LazyColumn(
    modifier = Modifier
      .fillMaxSize()
      .padding(horizontal = 14.dp),
    verticalArrangement = Arrangement.spacedBy(10.dp),
  ) {
    item {
      Spacer(modifier = Modifier.height(4.dp))
      SectionLabel("On-device models · SHA-256 verified")
    }
    item {
      Sheet {
        models.forEachIndexed { index, model ->
          if (index > 0) HorizontalDivider(thickness = 1.dp, color = c.border)
          val active = model.id == activeModelId
          val installed = model.id in installedIds
          val progress = downloads[model.id]
          val downloading = progress is DownloadProgress.Downloading
          val sizeMb = model.totalSizeBytes / 1_000_000
          val langLabel = if (model.languages.size > 3) {
            "${model.languages.size} languages"
          } else {
            model.languages.joinToString()
          }
          val credit = ModelCatalogue.credits[model.id].orEmpty()

          Column(
            modifier = Modifier
              .fillMaxWidth()
              .padding(horizontal = 12.dp, vertical = 11.dp),
            verticalArrangement = Arrangement.spacedBy(6.dp),
          ) {
            Row(
              modifier = Modifier.fillMaxWidth(),
              verticalAlignment = Alignment.CenterVertically,
              horizontalArrangement = Arrangement.SpaceBetween,
            ) {
              Column(modifier = Modifier.weight(1f)) {
                Text(
                  text = if (model.recommended) "${model.name} · Default" else model.name,
                  fontSize = 13.5.sp,
                  fontWeight = FontWeight.Medium,
                  color = c.textPrimary,
                )
                Text(
                  text = "$sizeMb MB · ~${model.estimatedRamMb} MB RAM · $langLabel",
                  fontSize = 11.5.sp,
                  color = c.textSecondary,
                )
                if (credit.isNotBlank()) {
                  Text(credit, fontSize = 10.5.sp, color = c.textMuted)
                }
              }
              Spacer(modifier = Modifier.width(8.dp))
              when {
                downloading -> CompactButton(label = "Cancel", onClick = { onCancel(model.id) })
                installed && active -> Text(
                  "Active",
                  fontSize = 11.5.sp,
                  fontWeight = FontWeight.Medium,
                  color = c.textSecondary,
                  modifier = Modifier.padding(horizontal = 6.dp),
                )
                installed -> Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                  CompactButton(label = "Use", onClick = { onSelect(model.id) }, primary = true)
                  CompactButton(label = "Remove", onClick = { onDelete(model.id) })
                }
                else -> CompactButton(label = "Get", onClick = { onDownload(model.id) }, primary = true)
              }
            }

            if (downloading) {
              val pct = if (progress.bytesTotal > 0L) {
                (progress.bytesDone.toFloat() / progress.bytesTotal.toFloat()).coerceIn(0f, 1f)
              } else {
                0f
              }
              LinearProgressIndicator(
                progress = { pct },
                color = c.textPrimary,
                trackColor = c.active,
                modifier = Modifier
                  .fillMaxWidth()
                  .height(2.dp),
              )
              Text(
                text = "${progress.bytesDone / 1_000_000} / ${progress.bytesTotal / 1_000_000} MB",
                fontSize = 11.sp,
                color = c.textMuted,
              )
            } else if (progress is DownloadProgress.Failed) {
              Text(progress.message, fontSize = 11.sp, color = c.danger)
            }
          }
        }
      }
    }
    item { Spacer(modifier = Modifier.height(10.dp)) }
  }
}

@Composable
private fun DictionaryTab(
  replacements: Map<String, String>,
  snippets: Map<String, String>,
  onAddReplacement: (String, String) -> Unit,
  onDeleteReplacement: (String) -> Unit,
  onAddSnippet: (String, String) -> Unit,
  onDeleteSnippet: (String) -> Unit,
) {
  val c = SfColors
  var spoken by remember { mutableStateOf("") }
  var written by remember { mutableStateOf("") }
  val canSave = spoken.isNotBlank() && written.isNotBlank()

  LazyColumn(
    modifier = Modifier
      .fillMaxSize()
      .padding(horizontal = 14.dp),
    verticalArrangement = Arrangement.spacedBy(12.dp),
  ) {
    item { Spacer(modifier = Modifier.height(2.dp)) }
    item {
      Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        SectionLabel("Add replacement or snippet")
        Sheet {
          Column(
            modifier = Modifier.padding(12.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
          ) {
            MinimalInput(value = spoken, onValueChange = { spoken = it }, placeholder = "When I say...")
            MinimalInput(value = written, onValueChange = { written = it }, placeholder = "Write...")
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
              CompactButton(
                label = "Add word",
                enabled = canSave,
                primary = true,
                onClick = {
                  onAddReplacement(spoken, written)
                  spoken = ""
                  written = ""
                },
              )
              CompactButton(
                label = "Add snippet",
                enabled = canSave,
                onClick = {
                  onAddSnippet(spoken, written)
                  spoken = ""
                  written = ""
                },
              )
            }
          }
        }
      }
    }

    item {
      Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        SectionLabel("Saved (${replacements.size + snippets.size})")
        Sheet {
          if (replacements.isEmpty() && snippets.isEmpty()) {
            Text(
              text = "No custom words or snippets yet.",
              fontSize = 13.sp,
              color = c.textMuted,
              modifier = Modifier.padding(horizontal = 12.dp, vertical = 14.dp),
            )
          } else {
            val all = replacements.entries.map { Triple("Word", it.key, it.value) } +
              snippets.entries.map { Triple("Snippet", it.key, it.value) }
            all.forEachIndexed { index, (kind, key, value) ->
              if (index > 0) HorizontalDivider(thickness = 1.dp, color = c.border)
              Row(
                modifier = Modifier
                  .fillMaxWidth()
                  .padding(start = 12.dp, end = 4.dp, top = 8.dp, bottom = 8.dp),
                verticalAlignment = Alignment.CenterVertically,
              ) {
                Column(modifier = Modifier.weight(1f)) {
                  Text("$key -> $value", fontSize = 13.sp, color = c.textPrimary)
                  Text(kind, fontSize = 10.5.sp, color = c.textMuted)
                }
                IconButton(
                  onClick = { if (kind == "Word") onDeleteReplacement(key) else onDeleteSnippet(key) },
                  modifier = Modifier.size(32.dp),
                ) {
                  Icon(
                    Icons.Rounded.Delete,
                    contentDescription = "Delete",
                    tint = c.textMuted,
                    modifier = Modifier.size(15.dp),
                  )
                }
              }
            }
          }
        }
      }
    }
    item { Spacer(modifier = Modifier.height(10.dp)) }
  }
}

@Composable
private fun SettingsTab(
  removeFillers: Boolean,
  spokenPunctuation: Boolean,
  autoStopOnSilence: Boolean,
  floatingBubbleEnabled: Boolean,
  darkTheme: Boolean,
  hasOverlayPermission: Boolean,
  onToggleFillers: (Boolean) -> Unit,
  onTogglePunctuation: (Boolean) -> Unit,
  onToggleAutoStop: (Boolean) -> Unit,
  onToggleDarkTheme: (Boolean) -> Unit,
  onToggleBubble: (Boolean) -> Unit,
  onRequestOverlay: () -> Unit,
) {
  val c = SfColors
  LazyColumn(
    modifier = Modifier
      .fillMaxSize()
      .padding(horizontal = 14.dp),
    verticalArrangement = Arrangement.spacedBy(12.dp),
  ) {
    item {
      Spacer(modifier = Modifier.height(4.dp))
      SectionLabel("Dictation")
      Spacer(modifier = Modifier.height(6.dp))
      Sheet {
        ToggleRow("Remove filler words", "Drop um, uh, er", removeFillers, onToggleFillers)
        HorizontalDivider(thickness = 1.dp, color = c.border)
        ToggleRow("Spoken punctuation", "Comma, period, new line", spokenPunctuation, onTogglePunctuation)
        HorizontalDivider(thickness = 1.dp, color = c.border)
        ToggleRow("Auto-stop on silence", "Stop after pausing", autoStopOnSilence, onToggleAutoStop)
      }
    }

    item {
      SectionLabel("App")
      Spacer(modifier = Modifier.height(6.dp))
      Sheet {
        ToggleRow(
          title = "Floating bubble",
          subtitle = if (hasOverlayPermission) "Show when minimized" else "Needs overlay permission",
          checked = floatingBubbleEnabled,
          onCheckedChange = onToggleBubble,
        )
        if (!hasOverlayPermission) {
          Row(modifier = Modifier.padding(start = 12.dp, bottom = 10.dp)) {
            CompactButton(label = "Grant overlay", onClick = onRequestOverlay)
          }
        }
        HorizontalDivider(thickness = 1.dp, color = c.border)
        ToggleRow("Dark theme", "Match desktop dark sheet", darkTheme, onToggleDarkTheme)
      }
    }

    item {
      val context = LocalContext.current
      SectionLabel("About")
      Spacer(modifier = Modifier.height(6.dp))
      Sheet {
        Row(
          modifier = Modifier
            .fillMaxWidth()
            .clickable {
              context.startActivity(
                Intent(Intent.ACTION_VIEW, Uri.parse("https://chrisd-7.github.io/superflow/privacy.html")),
              )
            }
            .padding(horizontal = 12.dp, vertical = 11.dp),
          verticalAlignment = Alignment.CenterVertically,
        ) {
          Column(modifier = Modifier.weight(1f)) {
            Text("Privacy policy", fontSize = 13.5.sp, color = c.textPrimary)
            Text("Audio stays on your device", fontSize = 11.5.sp, color = c.textMuted)
          }
          Text("Open", fontSize = 12.sp, color = c.textSecondary)
        }
      }
    }
    item { Spacer(modifier = Modifier.height(10.dp)) }
  }
}

@Composable
private fun ToggleRow(
  title: String,
  subtitle: String,
  checked: Boolean,
  onCheckedChange: (Boolean) -> Unit,
) {
  val c = SfColors
  Row(
    modifier = Modifier
      .fillMaxWidth()
      .padding(horizontal = 12.dp, vertical = 9.dp),
    verticalAlignment = Alignment.CenterVertically,
  ) {
    Column(modifier = Modifier.weight(1f)) {
      Text(title, fontSize = 13.5.sp, color = c.textPrimary)
      Text(subtitle, fontSize = 11.5.sp, color = c.textMuted)
    }
    Switch(
      checked = checked,
      onCheckedChange = onCheckedChange,
      colors = SwitchDefaults.colors(
        checkedTrackColor = c.btnPrimaryBg,
        checkedThumbColor = c.btnPrimaryText,
        uncheckedTrackColor = c.active,
        uncheckedThumbColor = c.textSecondary,
        uncheckedBorderColor = c.borderSubtle,
      ),
    )
  }
}

private fun copyToClipboard(context: Context, text: String) {
  val clipboard = context.getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
  clipboard.setPrimaryClip(ClipData.newPlainText("SuperFlow", text))
  Toast.makeText(context, "Copied", Toast.LENGTH_SHORT).show()
}

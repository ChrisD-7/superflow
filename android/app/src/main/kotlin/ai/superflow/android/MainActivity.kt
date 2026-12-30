package ai.superflow.android

import android.graphics.Color as AndroidColor
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.material3.Surface
import androidx.compose.runtime.SideEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.Modifier
import androidx.lifecycle.lifecycleScope
import ai.superflow.android.core.SuperFlowSettings
import ai.superflow.android.ime.PermissionsHelper
import ai.superflow.android.overlay.FloatingBubbleService
import ai.superflow.android.ui.theme.SfColors
import ai.superflow.android.ui.theme.SuperFlowTheme
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch

class MainActivity : ComponentActivity() {
  override fun onCreate(savedInstanceState: Bundle?) {
    super.onCreate(savedInstanceState)
    enableEdgeToEdge(
      statusBarStyle = SystemBarStyle.dark(AndroidColor.TRANSPARENT),
      navigationBarStyle = SystemBarStyle.dark(AndroidColor.TRANSPARENT),
    )
    val repository = (application as SuperFlowApplication).container.repository
    setContent {
      val settings by (repository?.settings ?: kotlinx.coroutines.flow.flowOf(SuperFlowSettings()))
        .collectAsState(initial = SuperFlowSettings())
      SideEffect {
        val bar = if (settings.darkTheme) {
          SystemBarStyle.dark(AndroidColor.TRANSPARENT)
        } else {
          SystemBarStyle.light(AndroidColor.TRANSPARENT, AndroidColor.TRANSPARENT)
        }
        enableEdgeToEdge(statusBarStyle = bar, navigationBarStyle = bar)
      }
      SuperFlowTheme(darkTheme = settings.darkTheme) {
        Surface(
          modifier = Modifier.fillMaxSize(),
          color = SfColors.frame,
        ) {
          MainNavigation()
        }
      }
    }
  }

  override fun onStart() {
    super.onStart()
    // Hide the floating bubble when the user brings the main Hub back into view.
    FloatingBubbleService.stop(this)
  }

  override fun onStop() {
    super.onStop()
    val container = (application as SuperFlowApplication).container
    val repository = container.repository ?: return
    if (isChangingConfigurations) return
    lifecycleScope.launch {
      val settings = repository.settings.first()
      if (settings.floatingBubbleEnabled && PermissionsHelper.canDrawOverlays(this@MainActivity)) {
        FloatingBubbleService.start(this@MainActivity)
      }
    }
  }
}

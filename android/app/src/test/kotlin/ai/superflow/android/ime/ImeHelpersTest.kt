package ai.superflow.android.ime

import org.junit.Assert.assertEquals
import org.junit.Test

class ImeHelpersTest {
  @Test
  fun formatDurationFormatsMinutesAndSeconds() {
    assertEquals("0:00", PermissionsHelper.formatDuration(0f))
    assertEquals("0:05", PermissionsHelper.formatDuration(5.4f))
    assertEquals("1:05", PermissionsHelper.formatDuration(65f))
    assertEquals("0:00", PermissionsHelper.formatDuration(-3f))
  }
}

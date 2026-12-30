package ai.superflow.android.core

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class ContractsSmokeTest {
  @Test
  fun modelDescriptorSumsFileSizes() {
    val model = ModelDescriptor(
      id = "starter-tiny",
      name = "Starter Tiny",
      engine = "sherpa-onnx",
      files = listOf(
        ModelFile("encoder.onnx", "https://example.com/e", 100L, "sha256:aaa"),
        ModelFile("decoder.onnx", "https://example.com/d", 50L, "sha256:bbb"),
      ),
      recommended = true,
    )
    assertEquals(150L, model.totalSizeBytes)
    assertTrue(model.recommended)
  }

  @Test
  fun speechStateAndSettingsDefaultsAreSane() {
    val settings = SuperFlowSettings()
    assertTrue(settings.removeFillers)
    assertTrue(settings.spokenPunctuation)
    val state: SpeechState = SpeechState.Idle
    assertEquals(SpeechState.Idle, state)
  }
}

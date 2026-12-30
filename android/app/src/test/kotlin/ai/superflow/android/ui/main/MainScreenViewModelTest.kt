package ai.superflow.android.ui.main

import ai.superflow.android.di.InMemorySuperFlowRepository
import ai.superflow.android.di.PlaceholderModelStore
import java.io.File
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

@OptIn(ExperimentalCoroutinesApi::class)
class MainScreenViewModelTest {
  private val dispatcher = StandardTestDispatcher()

  @Before
  fun setUp() {
    Dispatchers.setMain(dispatcher)
  }

  @After
  fun tearDown() {
    Dispatchers.resetMain()
  }

  @Test
  fun selectModelAndTogglesPersistInRepository() = runTest(dispatcher) {
    val repo = InMemorySuperFlowRepository()
    val store = PlaceholderModelStore(File(System.getProperty("java.io.tmpdir"), "sf-test-models"))
    val vm = MainScreenViewModel(repo, store)

    vm.selectModel("moonshine-tiny-int8")
    vm.toggleRemoveFillers(false)
    vm.toggleFloatingBubble(true)
    vm.addReplacement("super flow", "SuperFlow")
    vm.addSnippet("my cal", "https://cal.example/me")
    advanceUntilIdle()

    val saved = repo.settings.first()
    assertEquals("moonshine-tiny-int8", saved.modelId)
    assertFalse(saved.removeFillers)
    assertTrue(saved.floatingBubbleEnabled)
    assertEquals(mapOf("super flow" to "SuperFlow"), saved.replacements)
    assertEquals(mapOf("my cal" to "https://cal.example/me"), saved.snippets)
  }
}

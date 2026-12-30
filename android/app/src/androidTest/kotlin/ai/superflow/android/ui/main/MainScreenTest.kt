package ai.superflow.android.ui.main

import androidx.activity.ComponentActivity
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.test.onNodeWithText
import ai.superflow.android.ui.theme.SuperFlowTheme
import org.junit.Before
import org.junit.Rule
import org.junit.Test

/** UI tests for [MainScreen]. */
class MainScreenTest {

  @get:Rule val composeTestRule = createAndroidComposeRule<ComponentActivity>()

  @Before
  fun setup() {
    composeTestRule.setContent {
      SuperFlowTheme(darkTheme = true) {
        MainScreen()
      }
    }
  }

  @Test
  fun homeHeaderAndDictationsSection_exist() {
    composeTestRule.onNodeWithText("SuperFlow").assertExists()
    composeTestRule.onNodeWithText("Dictations").assertExists()
  }
}

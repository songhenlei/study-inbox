package org.studyinbox.mobile

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.lifecycle.viewmodel.compose.viewModel
import org.studyinbox.mobile.ui.StudyInboxApp
import org.studyinbox.mobile.ui.theme.StudyInboxTheme

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        setContent {
            StudyInboxTheme {
                StudyInboxApp(viewModel())
            }
        }
    }
}

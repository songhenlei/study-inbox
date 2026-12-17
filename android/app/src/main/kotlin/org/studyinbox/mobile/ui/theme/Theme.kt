package org.studyinbox.mobile.ui.theme

import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Shapes
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.dp

val StudyOrange = Color(0xFFFF9500)
val StudyGreen = Color(0xFF34C759)

private val Colors = lightColorScheme(
    primary = Color(0xFF007AFF),
    onPrimary = Color.White,
    primaryContainer = Color(0xFFE4F0FE),
    onPrimaryContainer = Color(0xFF0057BD),
    secondaryContainer = Color(0xFFE4F0FE),
    onSecondaryContainer = Color(0xFF0057BD),
    background = Color(0xFFF2F2F7),
    onBackground = Color(0xFF1C1C1E),
    surface = Color.White,
    onSurface = Color(0xFF1C1C1E),
    surfaceVariant = Color(0xFFE5E5EA),
    onSurfaceVariant = Color(0xFF8E8E93),
    outlineVariant = Color(0xFFE5E5EA),
    surfaceContainerLow = Color.White,
    error = Color(0xFFFF3B30),
)

private val StudyShapes = Shapes(
    small = RoundedCornerShape(12.dp),
    medium = RoundedCornerShape(20.dp),
)

@Composable
fun StudyInboxTheme(content: @Composable () -> Unit) {
    MaterialTheme(colorScheme = Colors, shapes = StudyShapes, content = content)
}

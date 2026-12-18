package org.studyinbox.mobile.ui

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.RowScope
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.Home
import androidx.compose.material.icons.filled.Info
import androidx.compose.material.icons.filled.DateRange
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.TopAppBarDefaults
import org.studyinbox.mobile.core.PC_ADDRESS_REQUIRED
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Text
import androidx.compose.material3.TopAppBar
import android.app.Activity
import android.content.ActivityNotFoundException
import android.net.Uri
import android.widget.Toast
import androidx.compose.ui.unit.dp
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.repeatOnLifecycle
import androidx.navigation.NavGraph.Companion.findStartDestination
import androidx.navigation.compose.NavHost
import androidx.navigation.compose.composable
import androidx.navigation.compose.currentBackStackEntryAsState
import androidx.navigation.compose.rememberNavController
import org.studyinbox.mobile.PcOverviewState
import org.studyinbox.mobile.StudyInboxAndroidViewModel
import org.studyinbox.mobile.login.PlatformLoginActivity

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun StudyInboxApp(vm: StudyInboxAndroidViewModel) {
    val state by vm.model.state.collectAsStateWithLifecycle()
    val nav = rememberNavController()
    val context = LocalContext.current
    val snackbar = remember { SnackbarHostState() }
    val overview by vm.overview.collectAsStateWithLifecycle()
    val bridge by vm.bridgeUi.collectAsStateWithLifecycle()
    val calendar = rememberLauncherForActivityResult(ActivityResultContracts.CreateDocument("text/calendar")) { uri ->
        vm.saveCalendar(uri) { ok ->
            Toast.makeText(context, if (ok) "日程已保存" else "日程保存失败", Toast.LENGTH_SHORT).show()
        }
    }
    val calendarReady by vm.calendarReady.collectAsStateWithLifecycle()
    LaunchedEffect(calendarReady) {
        if (calendarReady) {
            vm.calendarPickerOpened()
            try {
                calendar.launch("study-inbox-schedule.ics")
            } catch (_: ActivityNotFoundException) {
                vm.saveCalendar(null) {}
                Toast.makeText(context, "找不到系统文件保存器", Toast.LENGTH_LONG).show()
            }
        }
    }
    val exportCalendar = vm::fetchCalendar
    val pdfPicker = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        uri?.let(vm::importTimetable)
    }
    val loginLauncher = rememberLauncherForActivityResult(ActivityResultContracts.StartActivityForResult()) { result ->
        val platform = result.data?.getStringExtra(PlatformLoginActivity.EXTRA_PLATFORM)
        if (result.resultCode == Activity.RESULT_OK && !platform.isNullOrBlank()) vm.onLoginFinished(platform)
    }
    val lifecycleOwner = LocalLifecycleOwner.current
    LaunchedEffect(lifecycleOwner) {
        lifecycleOwner.lifecycle.repeatOnLifecycle(Lifecycle.State.RESUMED) {
            vm.reloadLocal()
        }
    }
    val entry by nav.currentBackStackEntryAsState()
    val route = entry?.destination?.route ?: "learning"
    LaunchedEffect(state.notice) {
        val text = state.notice ?: return@LaunchedEffect
        snackbar.showSnackbar(text)
        vm.consumeNotice(text)
    }
    val tabs = setOf("learning", "schedule", "grades", "settings")
    LaunchedEffect(route, state.baseUrl, state.agentToken) {
        when (route) {
            "settings" -> vm.refreshPlatforms()
            "ignored" -> vm.refreshIgnored()
            "schedule", "grades" -> if (state.baseUrl.isNotBlank()) vm.refreshOverview()
        }
    }
    val pageData = if (overview.origin == state.baseUrl) overview else PcOverviewState()
    Scaffold(
        snackbarHost = { SnackbarHost(snackbar) },
        topBar = {
            TopAppBar(
                title = { Text(titleFor(route), style = MaterialTheme.typography.headlineMedium) },
                colors = TopAppBarDefaults.topAppBarColors(containerColor = MaterialTheme.colorScheme.background),
                navigationIcon = {
                    if (route !in tabs) {
                        IconButton(onClick = { nav.popBackStack() }) {
                            Icon(Icons.AutoMirrored.Filled.ArrowBack, contentDescription = "返回")
                        }
                    }
                },
                actions = {
                    if (route == "learning") {
                        Button(onClick = vm::syncAll, enabled = !state.busy, shape = MaterialTheme.shapes.small,
                            modifier = Modifier.padding(end = 16.dp)) {
                            Text(if (state.sync?.running == true) "正在同步" else "全部同步")
                        }
                    }
                },
            )
        },
        bottomBar = {
            if (route in tabs) {
                NavigationBar(containerColor = MaterialTheme.colorScheme.surface) {
                    BarItem("learning", "学习", Icons.Filled.Home, route, nav)
                    BarItem("schedule", "日程表", Icons.Filled.DateRange, route, nav)
                    BarItem("grades", "课程成绩", Icons.Filled.Info, route, nav)
                    BarItem("settings", "设置", Icons.Filled.Settings, route, nav)
                }
            }
        },
    ) { padding ->
        Column(Modifier.padding(padding).fillMaxSize()) {
            if (state.busy && !state.refreshing) {
                LinearProgressIndicator(Modifier.fillMaxWidth())
            }
            NavHost(
                navController = nav,
                startDestination = "learning",
                modifier = Modifier.weight(1f).fillMaxWidth(),
            ) {
                composable("learning") {
                    LearningScreen(
                        state = state,
                        overview = pageData,
                        onRefreshData = { if (state.baseUrl.isNotBlank()) vm.refreshOverview() },
                        onIgnore = { vm.ignoreTask(it) },
                        onOpen = { id -> nav.navigate("detail/${Uri.encode(id)}") },
                        onRefresh = { vm.refreshTasks(true) },
                        onSettings = {
                            nav.navigate("settings") {
                                popUpTo(nav.graph.findStartDestination().id) { saveState = true }
                                launchSingleTop = true
                                restoreState = true
                            }
                        },
                    )
                }
                composable("detail/{id}") { detail ->
                    DetailScreen(
                        state = state.copy(selectedId = detail.arguments?.getString("id")),
                        onStatus = vm::setStatus,
                        onIgnore = { id -> vm.ignoreTask(id) { ok -> if (ok) nav.popBackStack() } },
                        onDelete = { id -> vm.deleteTask(id) { ok -> if (ok) nav.popBackStack() } },
                    )
                }
                composable("ignored") {
                    IgnoredScreen(state, vm::restore, { vm.deleteTask(it) }, vm::refreshIgnored)
                }
                composable("settings") {
                    SettingsScreen(
                        state, pageData, vm::submitPc, vm::refreshOverview, vm::syncAll, vm::syncPlatform,
                        { platform -> loginLauncher.launch(PlatformLoginActivity.intent(context, platform)) },
                        vm::clearLogin,
                        { nav.navigate("ignored") }, { nav.navigate("pc") }, { nav.navigate("bridge") },
                    )
                }
                composable("schedule") {
                    Column {
                        OverviewHeader(pageData, vm::refreshOverview, state.baseUrl.isNotBlank())
                        ScheduleScreen(pageData, vm, exportCalendar, state.baseUrl.isNotBlank()) {
                            if (state.baseUrl.isBlank()) {
                                Toast.makeText(context, PC_ADDRESS_REQUIRED, Toast.LENGTH_LONG).show()
                            } else {
                                try {
                                    pdfPicker.launch(arrayOf("application/pdf"))
                                } catch (_: android.content.ActivityNotFoundException) {
                                    Toast.makeText(context, "找不到系统文件选择器", Toast.LENGTH_LONG).show()
                                }
                            }
                        }
                    }
                }
                composable("grades") {
                    Column {
                        OverviewHeader(pageData, vm::refreshOverview, state.baseUrl.isNotBlank())
                        GradesScreen(pageData, vm)
                    }
                }
                composable("pc") {
                    PcWebScreen(state.baseUrl, state.agentToken, exportCalendar)
                }
                composable("bridge") {
                    BridgeScreen(bridge, vm)
                }
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun RowScope.BarItem(
    route: String,
    label: String,
    icon: androidx.compose.ui.graphics.vector.ImageVector,
    current: String,
    nav: androidx.navigation.NavHostController,
) {
    NavigationBarItem(
        selected = current == route,
        onClick = {
            nav.navigate(route) {
                popUpTo(nav.graph.findStartDestination().id) { saveState = true }
                launchSingleTop = true
                restoreState = true
            }
        },
        icon = { Icon(icon, contentDescription = null) },
        label = { Text(label) },
    )
}

private fun titleFor(route: String) = when (route) {
    "detail/{id}" -> "事务详情"
    "ignored" -> "已忽略"
    "settings" -> "设置"
    "schedule" -> "日程表"
    "grades" -> "课程成绩"
    "pc" -> "电脑版（备用）"
    "bridge" -> "外部 Agent（文件桥）"
    else -> "学习"
}

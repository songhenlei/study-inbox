package org.studyinbox.mobile.ui

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.RowScope
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.automirrored.filled.List
import androidx.compose.material.icons.filled.Home
import androidx.compose.material.icons.filled.Info
import androidx.compose.material.icons.filled.Refresh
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
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import android.app.Activity
import android.widget.Toast
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.material3.OutlinedButton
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
    val exportCalendar: () -> Unit = {
        vm.fetchCalendar { ready ->
            if (ready) calendar.launch("study-inbox-schedule.ics")
            else Toast.makeText(context, "导出失败，请检查电脑连接", Toast.LENGTH_SHORT).show()
        }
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
    val route = entry?.destination?.route ?: "inbox"
    LaunchedEffect(state.notice) {
        val text = state.notice ?: return@LaunchedEffect
        snackbar.showSnackbar(text)
        vm.consumeNotice(text)
    }
    val overviewRoutes = setOf("schedule", "grades", "online")
    LaunchedEffect(route, state.baseUrl, state.agentToken) {
        when (route) {
            "platforms" -> vm.refreshPlatforms()
            "ignored" -> vm.refreshIgnored()
            in overviewRoutes -> vm.refreshOverview()
        }
    }
    Scaffold(
        snackbarHost = { SnackbarHost(snackbar) },
        topBar = {
            TopAppBar(
                title = { Text(titleFor(route)) },
                navigationIcon = {
                    if (route == "detail" || route == "pc" || route == "bridge" || route in overviewRoutes) {
                        IconButton(onClick = { nav.popBackStack() }) {
                            Icon(Icons.AutoMirrored.Filled.ArrowBack, contentDescription = "返回")
                        }
                    }
                },
                actions = {
                    if (route == "settings" || route == "overview") {
                        TextButton(onClick = { nav.navigate("pc") }) { Text("电脑端") }
                    }
                    if (route == "inbox" || route == "platforms") {
                        TextButton(onClick = { vm.syncAll() }, enabled = !state.busy) {
                            Text("同步")
                        }
                    }
                    if (route == "inbox") {
                        IconButton(onClick = { vm.refreshTasks(true) }, enabled = !state.busy) {
                            Icon(Icons.Filled.Refresh, contentDescription = "刷新")
                        }
                    }
                },
            )
        },
        bottomBar = {
            if (route !in setOf("detail", "pc", "bridge")) {
                NavigationBar {
                    BarItem("inbox", "收件箱", Icons.Filled.Home, route, nav)
                    BarItem("platforms", "平台", Icons.Filled.Info, route, nav)
                    BarItem("ignored", "已忽略", Icons.AutoMirrored.Filled.List, route, nav)
                    BarItem("overview", "总览", Icons.Filled.Info, if (route in overviewRoutes) "overview" else route, nav)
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
            startDestination = "inbox",
            modifier = Modifier.weight(1f).fillMaxWidth(),
        ) {
            composable("inbox") {
                InboxScreen(
                    state = state,
                    onQuery = vm::setQuery,
                    onOpen = { id ->
                        vm.selectTask(id)
                        nav.navigate("detail")
                    },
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
            composable("detail") {
                DetailScreen(
                    state = state,
                    onStatus = vm::setStatus,
                    onIgnore = { id -> vm.ignoreTask(id) { ok -> if (ok) nav.popBackStack() } },
                    onDelete = { id -> vm.deleteTask(id) { ok -> if (ok) nav.popBackStack() } },
                )
            }
            composable("platforms") {
                PlatformScreen(
                    state = state,
                    onSync = vm::syncPlatform,
                    onSyncAll = vm::syncAll,
                    onLogin = { platform -> loginLauncher.launch(PlatformLoginActivity.intent(context, platform)) },
                    onClear = vm::clearLogin,
                    onRetry = vm::refreshPlatforms,
                )
            }
            composable("ignored") {
                IgnoredScreen(state = state, onRestore = vm::restore, onRetry = vm::refreshIgnored)
            }
            composable("settings") {
                SettingsScreen(state = state, onSave = vm::submitPc, onRetest = vm::retest,
                    onBridge = { nav.navigate("bridge") })
            }
            composable("overview") {
                Column(Modifier.fillMaxSize().padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    for ((target, label) in listOf("schedule" to "日程表", "grades" to "成绩", "online" to "网课")) {
                        OutlinedButton(onClick = { nav.navigate(target) }, modifier = Modifier.fillMaxWidth()) { Text(label) }
                    }
                }
            }
            composable("schedule") {
                Column {
                    OverviewHeader(overview, vm::refreshOverview)
                    ScheduleScreen(overview, vm, exportCalendar, state.baseUrl.isNotBlank())
                }
            }
            composable("grades") {
                Column {
                    OverviewHeader(overview, vm::refreshOverview)
                    GradesScreen(overview, vm)
                }
            }
            composable("online") {
                Column {
                    OverviewHeader(overview, vm::refreshOverview)
                    OnlineCoursesScreen(overview)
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
        icon = { Icon(icon, contentDescription = label) },
        label = { Text(label) },
    )
}

private fun titleFor(route: String) = when (route) {
    "detail" -> "事务详情"
    "platforms" -> "平台与同步"
    "ignored" -> "已忽略"
    "settings" -> "连接设置"
    "overview" -> "电脑总览"
    "schedule" -> "日程表"
    "grades" -> "成绩"
    "online" -> "网课"
    "pc" -> "电脑端完整视图"
    "bridge" -> "外部 Agent（文件桥）"
    else -> "学习收件箱"
}

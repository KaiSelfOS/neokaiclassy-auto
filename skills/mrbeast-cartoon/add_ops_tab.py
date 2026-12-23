with open("app/src/main/java/com/anurag/kaiselfos/MainActivity.kt", "r", encoding="utf-8") as f:
    code = f.read()

# 1. Add OPS tab to bottom nav items if not present
if '"OPS"' not in code:
    code = code.replace(
        'listOf("Home", "KaiTalk", "Lock")',
        'listOf("Home", "KaiTalk", "Lock", "OPS")'
    )
    code = code.replace(
        'listOf("HOME", "KAITALK", "LOCK")',
        'listOf("HOME", "KAITALK", "LOCK", "OPS")'
    )

# 2. Add OpsStudioScreen composable before TodayAndLockScreen
ops_composable = '''@Composable
fun KaiOpsStudioScreen(prefs: AppPrefs) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    var statusText by remember { mutableStateOf("Checking Kai Ops Engine...") }
    var filesText by remember { mutableStateOf("Tap Refresh to scan Download/KaiCartoon") }
    var serverOnline by remember { mutableStateOf(false) }

    fun checkLocalFiles() {
        val dir = java.io.File("/sdcard/Download/KaiCartoon")
        if (dir.exists()) {
            val mp4s = dir.listFiles()?.filter { it.name.endsWith(".mp4") || it.name.endsWith(".jpg") } ?: emptyList()
            filesText = if (mp4s.isEmpty()) "No videos yet in Download/KaiCartoon"
            else mp4s.joinToString("\\n") { "🎬 ${it.name} (${it.length() / (1024 * 1024)} MB)" }
        } else {
            filesText = "Folder /sdcard/Download/KaiCartoon not created yet."
        }
    }

    fun pingOpsServer(action: String? = null) {
        scope.launch(kotlinx.coroutines.Dispatchers.IO) {
            try {
                val url = java.net.URL(if (action == null) "http://127.0.0.1:8080/api/status" else "http://127.0.0.1:8080/api/action")
                val conn = url.openConnection() as java.net.HttpURLConnection
                conn.connectTimeout = 2500
                conn.readTimeout = 2500
                if (action != null) {
                    conn.requestMethod = "POST"
                    conn.setRequestProperty("Content-Type", "application/json")
                    conn.doOutput = true
                    conn.outputStream.write("""{"action":"$action"}""".toByteArray())
                }
                val resp = conn.inputStream.bufferedReader().readText()
                kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.Main) {
                    serverOnline = true
                    statusText = if (action != null) "Command '$action' sent! Rendering in background." else "ENGINE ONLINE • Connected to Ubuntu Ops"
                    checkLocalFiles()
                }
            } catch (e: Exception) {
                kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.Main) {
                    serverOnline = false
                    statusText = "Background Engine Sleeping • Tap 'Wake Engine' once"
                    checkLocalFiles()
                }
            }
        }
    }

    LaunchedEffect(Unit) { pingOpsServer() }

    LazyColumn(verticalArrangement = Arrangement.spacedBy(12.dp), contentPadding = PaddingValues(bottom = 24.dp)) {
        item {
            GlassCard(glowColor = if (serverOnline) NeonCyan else NeonPink) {
                Text("NEOKAICLASSY // OPS STUDIO", fontSize = 10.sp, fontWeight = FontWeight.Black, color = NeonCyan, letterSpacing = 1.sp)
                Text(statusText, color = Color.White, fontWeight = FontWeight.Bold, fontSize = 13.sp)
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.fillMaxWidth()) {
                    NeonButton(
                        text = "RENDER VIDEO",
                        icon = Icons.Default.PlayArrow,
                        colors = listOf(NeonCyan, NeonViolet),
                        modifier = Modifier.weight(1f)
                    ) { pingOpsServer("render") }
                    NeonButton(
                        text = "CUT SHORTS",
                        icon = Icons.Default.Bolt,
                        colors = listOf(NeonAmber, NeonPink),
                        modifier = Modifier.weight(1f)
                    ) { pingOpsServer("shorts") }
                }
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.fillMaxWidth()) {
                    NeonButton(
                        text = "SYNC GALLERY",
                        icon = Icons.Default.Check,
                        colors = listOf(NeonViolet, NeonCyan),
                        modifier = Modifier.weight(1f)
                    ) { pingOpsServer("sync") }
                    NeonButton(
                        text = "WAKE ENGINE",
                        icon = Icons.Default.Refresh,
                        colors = listOf(NeonPink, NeonAmber),
                        modifier = Modifier.weight(1f)
                    ) {
                        try {
                            val i = Intent().apply {
                                setClassName("com.termux", "com.termux.app.RunCommandService")
                                action = "com.termux.RUN_COMMAND"
                                putExtra("com.termux.RUN_COMMAND_PATH", "/data/data/com.termux/files/home/.termux/boot/start_kai_ops.sh")
                                putExtra("com.termux.RUN_COMMAND_BACKGROUND", true)
                            }
                            context.startService(i)
                            statusText = "Waking background engine silently..."
                        } catch (_: Exception) {
                            pingOpsServer()
                        }
                    }
                }
            }
        }
        item {
            GlassCard(glowColor = NeonViolet) {
                Text("READY VIDEOS IN PHONE STORAGE", fontSize = 10.sp, fontWeight = FontWeight.Bold, color = NeonViolet)
                Text(filesText, color = Color.White, fontSize = 12.sp, lineHeight = 19.sp)
            }
        }
    }
}

'''

if "fun KaiOpsStudioScreen" not in code:
    code = code.replace("@Composable\nfun TodayAndLockScreen", ops_composable + "@Composable\nfun TodayAndLockScreen")

# Wire tab index 3 to KaiOpsStudioScreen
code = code.replace(
    "2 -> TodayAndLockScreen(prefs)",
    "2 -> TodayAndLockScreen(prefs)\n                    3 -> KaiOpsStudioScreen(prefs)"
)

with open("app/src/main/java/com/anurag/kaiselfos/MainActivity.kt", "w", encoding="utf-8") as f:
    f.write(code)
print("OPS STUDIO TAB ADDED TO KAISELFOS!")

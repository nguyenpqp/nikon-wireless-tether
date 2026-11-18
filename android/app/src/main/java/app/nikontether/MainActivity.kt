package app.nikontether

import android.Manifest
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.repeatOnLifecycle
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.withContext

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        enableEdgeToEdge()
        super.onCreate(savedInstanceState)
        setContent {
            MaterialTheme {
                MainScreen()
            }
        }
    }
}

private val permissions = buildList {
    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
        add(Manifest.permission.POST_NOTIFICATIONS)
        add(Manifest.permission.READ_MEDIA_IMAGES)
    } else {
        add(Manifest.permission.READ_EXTERNAL_STORAGE)
    }
    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.CINNAMON_BUN) add(Manifest.permission.ACCESS_LOCAL_NETWORK)
}.toTypedArray()

@Composable
private fun MainScreen() {
    val context = LocalContext.current
    val state by TetherState.flow.collectAsStateWithLifecycle()
    val password = remember { Settings.password(context) }
    var addresses by remember { mutableStateOf(emptyList<LocalAddress>()) }
    var denied by remember { mutableStateOf(emptySet<String>()) }
    fun missingPermissions() = permissions.filterTo(HashSet()) {
        ContextCompat.checkSelfPermission(context, it) != PackageManager.PERMISSION_GRANTED
    }
    val request = rememberLauncherForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) {
        denied = missingPermissions()
    }
    LaunchedEffect(Unit) {
        val missing = missingPermissions()
        if (missing.isNotEmpty()) request.launch(missing.toTypedArray())
    }
    // Hotspots, Wi-Fi and permissions change while the app is open, and no callback reports a hotspot starting.
    val lifecycle = LocalLifecycleOwner.current.lifecycle
    LaunchedEffect(lifecycle) {
        lifecycle.repeatOnLifecycle(Lifecycle.State.STARTED) {
            while (true) {
                addresses = withContext(Dispatchers.IO) { localAddresses(context) }
                if (denied.isNotEmpty()) denied = missingPermissions()
                delay(3_000)
            }
        }
    }

    Scaffold { padding ->
        Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(padding)
                .verticalScroll(rememberScrollState())
                .padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(16.dp),
        ) {
            Text(stringResource(R.string.app_name), style = MaterialTheme.typography.headlineMedium)
            StatusCard(state, Manifest.permission.ACCESS_LOCAL_NETWORK in denied)
            CameraSetupCard(addresses, password)
            PermissionNotes(denied)
        }
    }
}

@Composable
private fun StatusCard(state: TetherState, localNetworkDenied: Boolean) {
    val context = LocalContext.current
    Card(modifier = Modifier.fillMaxWidth()) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            if (localNetworkDenied) {
                Text(stringResource(R.string.local_network_denied), color = MaterialTheme.colorScheme.error)
            }
            when (state) {
                is TetherState.Running -> {
                    Text(stringResource(R.string.status_running), style = MaterialTheme.typography.titleMedium)
                    Text(stringResource(R.string.received_count, state.received))
                    Text(stringResource(R.string.last_photo, state.last ?: stringResource(R.string.none)))
                    OutlinedButton(onClick = { TetherService.stop(context) }) { Text(stringResource(R.string.stop)) }
                }
                else -> {
                    Text(stringResource(R.string.status_stopped), style = MaterialTheme.typography.titleMedium)
                    if (state is TetherState.Failed) {
                        Text(state.message, color = MaterialTheme.colorScheme.error)
                    }
                    Button(onClick = { TetherService.start(context) }) { Text(stringResource(R.string.start)) }
                }
            }
        }
    }
}

@Composable
private fun CameraSetupCard(addresses: List<LocalAddress>, password: String) {
    Card(modifier = Modifier.fillMaxWidth()) {
        SelectionContainer {
            Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(stringResource(R.string.camera_setup), style = MaterialTheme.typography.titleMedium)
                Text(stringResource(R.string.address_hint), style = MaterialTheme.typography.bodySmall)
                if (addresses.isEmpty()) Text(stringResource(R.string.no_address))
                addresses.forEach {
                    Field(
                        stringResource(R.string.address),
                        it.address,
                        "${stringResource(it.network)} (${it.interfaceName})",
                    )
                }
                Field(stringResource(R.string.port), Settings.PORT.toString())
                Field(stringResource(R.string.user), Settings.USER)
                Field(stringResource(R.string.password), password)
                Field(stringResource(R.string.pasv), "ON")
            }
        }
    }
}

@Composable
private fun Field(label: String, value: String, note: String? = null) {
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        Text("$label:", modifier = Modifier.padding(end = 4.dp))
        Text(value, fontFamily = FontFamily.Monospace, fontWeight = FontWeight.Bold)
        if (note != null) Text(note, style = MaterialTheme.typography.bodySmall)
    }
}

@Composable
private fun PermissionNotes(denied: Set<String>) {
    if (Manifest.permission.POST_NOTIFICATIONS in denied) {
        Text(stringResource(R.string.notifications_denied), style = MaterialTheme.typography.bodySmall)
    }
    if (Manifest.permission.READ_MEDIA_IMAGES in denied || Manifest.permission.READ_EXTERNAL_STORAGE in denied) {
        Text(stringResource(R.string.read_denied), style = MaterialTheme.typography.bodySmall)
    }
}

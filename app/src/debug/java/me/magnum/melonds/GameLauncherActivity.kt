package me.magnum.melonds

import android.app.Activity
import android.content.Intent
import android.net.Uri
import android.os.Bundle

class GameLauncherActivity : Activity() {

    private val prefs by lazy { getSharedPreferences("game_launcher", MODE_PRIVATE) }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val saved = prefs.getString("rom_uri", null)?.let { Uri.parse(it) }
        if (saved != null && hasAccess(saved)) launch(saved) else pickRom()
    }

    private fun hasAccess(uri: Uri): Boolean =
        contentResolver.persistedUriPermissions.any { it.uri == uri && it.isReadPermission }

    private fun pickRom() {
        val intent = Intent(Intent.ACTION_OPEN_DOCUMENT).apply {
            addCategory(Intent.CATEGORY_OPENABLE)
            type = "*/*"
            addFlags(
                Intent.FLAG_GRANT_READ_URI_PERMISSION or
                    Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION
            )
        }
        startActivityForResult(intent, 1)
    }

    @Deprecated("Deprecated in Java")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        val uri = data?.data
        if (requestCode == 1 && resultCode == RESULT_OK && uri != null) {
            contentResolver.takePersistableUriPermission(uri, Intent.FLAG_GRANT_READ_URI_PERMISSION)
            prefs.edit().putString("rom_uri", uri.toString()).apply()
            launch(uri)
        } else {
            finish()
        }
    }

    private fun launch(uri: Uri) {
        val intent = Intent().apply {
            setClassName(this@GameLauncherActivity, "me.magnum.melonds.ui.emulator.EmulatorActivity")
            data = uri
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        }
        startActivity(intent)
        finish()
    }
}

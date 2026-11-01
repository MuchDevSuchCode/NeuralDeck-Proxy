package com.neuraldeck.chat.util

import android.content.ContentValues
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Environment
import android.provider.MediaStore
import androidx.core.content.FileProvider
import java.io.File

/** Files the deck's tools made, saved where the Files app shows them, then opened. */
object Downloads {
    /** Writes the bytes into Downloads and returns a URI another app can open. */
    fun save(ctx: Context, name: String, mime: String, bytes: ByteArray): Uri {
        val safe = name.replace(Regex("""[\\/:*?"<>|]"""), "_").ifBlank { "file" }
        if (Build.VERSION.SDK_INT >= 29) {
            val values = ContentValues().apply {
                put(MediaStore.Downloads.DISPLAY_NAME, safe)
                put(MediaStore.Downloads.MIME_TYPE, mime.substringBefore(';').trim().ifBlank { "application/octet-stream" })
                put(MediaStore.Downloads.IS_PENDING, 1)
            }
            val resolver = ctx.contentResolver
            val uri = resolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values) ?: throw IllegalStateException("could not create the download")
            resolver.openOutputStream(uri)!!.use { it.write(bytes) }
            values.clear(); values.put(MediaStore.Downloads.IS_PENDING, 0)
            resolver.update(uri, values, null, null)
            return uri
        }
        val dir = ctx.getExternalFilesDir(Environment.DIRECTORY_DOWNLOADS) ?: ctx.filesDir
        val f = File(dir, safe)
        f.writeBytes(bytes)
        return FileProvider.getUriForFile(ctx, ctx.packageName + ".files", f)
    }

    /** Opens the saved file with whatever handles its type; false when nothing does. */
    fun open(ctx: Context, uri: Uri, mime: String): Boolean {
        val intent = Intent(Intent.ACTION_VIEW).apply {
            setDataAndType(uri, mime.substringBefore(';').trim().ifBlank { "*/*" })
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK)
        }
        return runCatching { ctx.startActivity(intent); true }.getOrDefault(false)
    }
}

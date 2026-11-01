package com.neuraldeck.chat.util

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.net.Uri
import android.provider.OpenableColumns
import android.util.Base64
import java.io.File
import java.io.FileOutputStream
import java.util.UUID
import kotlin.math.sqrt

object Images {
    /** Where attached images live; they are referenced by path from messages. */
    fun dir(ctx: Context): File = File(ctx.filesDir, "attachments").apply { mkdirs() }

    fun displayName(ctx: Context, uri: Uri): String {
        ctx.contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use { c ->
            if (c.moveToFirst()) c.getString(0)?.let { return it }
        }
        return uri.lastPathSegment ?: "file"
    }

    /**
     * Copies an image into app storage, downscaled to at most [maxMPixels]
     * megapixels (0 = no limit) and re-encoded as JPEG, so a 50 MP photo does
     * not become a 60 MB base64 request.
     */
    fun importImage(ctx: Context, uri: Uri, maxMPixels: Double): File? {
        val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        // inJustDecodeBounds always returns null; only the stream being openable matters here
        val opened = ctx.contentResolver.openInputStream(uri)?.use { BitmapFactory.decodeStream(it, null, bounds); true }
        if (opened != true) return null
        val w = bounds.outWidth; val h = bounds.outHeight
        if (w <= 0 || h <= 0) return null
        val limit = if (maxMPixels > 0) maxMPixels * 1_000_000 else Double.MAX_VALUE
        var sample = 1
        while ((w.toDouble() / sample) * (h.toDouble() / sample) > limit * 2) sample *= 2
        val opts = BitmapFactory.Options().apply { inSampleSize = sample }
        var bmp = ctx.contentResolver.openInputStream(uri)?.use { BitmapFactory.decodeStream(it, null, opts) } ?: return null
        val px = bmp.width.toDouble() * bmp.height
        if (px > limit) {
            val scale = sqrt(limit / px)
            val nw = (bmp.width * scale).toInt().coerceAtLeast(1)
            val nh = (bmp.height * scale).toInt().coerceAtLeast(1)
            bmp = Bitmap.createScaledBitmap(bmp, nw, nh, true)
        }
        // a phone camera stores the sensor's landscape pixels with an orientation tag; re-encoding drops the tag, so turn the pixels
        val orientation = ctx.contentResolver.openInputStream(uri)?.use { s ->
            runCatching { android.media.ExifInterface(s).getAttributeInt(android.media.ExifInterface.TAG_ORIENTATION, 1) }.getOrDefault(1)
        } ?: 1
        val m = android.graphics.Matrix()
        when (orientation) {
            android.media.ExifInterface.ORIENTATION_ROTATE_90 -> m.postRotate(90f)
            android.media.ExifInterface.ORIENTATION_ROTATE_180 -> m.postRotate(180f)
            android.media.ExifInterface.ORIENTATION_ROTATE_270 -> m.postRotate(270f)
            android.media.ExifInterface.ORIENTATION_FLIP_HORIZONTAL -> m.postScale(-1f, 1f)
            android.media.ExifInterface.ORIENTATION_FLIP_VERTICAL -> m.postScale(1f, -1f)
            android.media.ExifInterface.ORIENTATION_TRANSPOSE -> { m.postRotate(90f); m.postScale(-1f, 1f) }
            android.media.ExifInterface.ORIENTATION_TRANSVERSE -> { m.postRotate(270f); m.postScale(-1f, 1f) }
        }
        if (!m.isIdentity) bmp = Bitmap.createBitmap(bmp, 0, 0, bmp.width, bmp.height, m, true)
        val out = File(dir(ctx), "${UUID.randomUUID()}.jpg")
        FileOutputStream(out).use { bmp.compress(Bitmap.CompressFormat.JPEG, 90, it) }
        return out
    }

    fun dataUrl(file: File): String {
        val bytes = file.readBytes()
        return "data:image/jpeg;base64," + Base64.encodeToString(bytes, Base64.NO_WRAP)
    }

    fun readText(ctx: Context, uri: Uri, maxChars: Int = 400_000): String? =
        ctx.contentResolver.openInputStream(uri)?.use { it.bufferedReader().readText().take(maxChars) }

    fun looksText(mime: String?, name: String): Boolean {
        if (mime != null && (mime.startsWith("text/") || mime in setOf("application/json", "application/xml", "application/x-yaml", "application/javascript"))) return true
        val ext = name.substringAfterLast('.', "").lowercase()
        return ext in setOf("txt", "md", "json", "yaml", "yml", "xml", "csv", "log", "py", "js", "ts", "kt", "java", "c", "h", "cpp", "rs", "go", "sh", "ps1", "html", "css", "toml", "ini", "cfg", "sql")
    }
}

package app.nikontether.save

import android.content.ContentResolver
import android.content.ContentValues
import android.os.Build
import android.os.Bundle
import android.provider.MediaStore
import android.provider.MediaStore.Images.Media
import java.io.File
import java.io.IOException

/** The Gallery album `Pictures/NikonTether`. Without read permission, [names] only sees this app's own photos. */
class MediaStoreAlbum(private val resolver: ContentResolver) : Album {
    private val collection = Media.getContentUri(MediaStore.VOLUME_EXTERNAL_PRIMARY)

    override fun names(): Set<String> {
        val query = Bundle().apply {
            putString(ContentResolver.QUERY_ARG_SQL_SELECTION, "${Media.RELATIVE_PATH} = ?")
            putStringArray(ContentResolver.QUERY_ARG_SQL_SELECTION_ARGS, arrayOf("$RELATIVE_PATH/"))
            // A trashed photo still holds its file name until it is purged.
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
                putInt(MediaStore.QUERY_ARG_MATCH_TRASHED, MediaStore.MATCH_INCLUDE)
                putInt(MediaStore.QUERY_ARG_MATCH_PENDING, MediaStore.MATCH_INCLUDE)
            }
        }
        return resolver.query(collection, arrayOf(Media.DISPLAY_NAME), query, null)?.use { cursor ->
            buildSet { while (cursor.moveToNext()) add(cursor.getString(0)) }
        } ?: throw IOException("MediaStore query failed")
    }

    override fun add(name: String, file: File): UploadResult.Saved {
        val values = ContentValues().apply {
            put(Media.DISPLAY_NAME, name)
            put(Media.MIME_TYPE, "image/jpeg")
            put(Media.RELATIVE_PATH, RELATIVE_PATH)
            put(Media.IS_PENDING, 1)
        }
        val uri = resolver.insert(collection, values) ?: throw IOException("MediaStore refused $name")
        try {
            val out = resolver.openOutputStream(uri) ?: throw IOException("cannot write $uri")
            out.use { file.inputStream().use { input -> input.copyTo(it) } }
            resolver.update(uri, ContentValues().apply { put(Media.IS_PENDING, 0) }, null, null)
        } catch (e: Exception) {
            resolver.delete(uri, null, null)
            throw e
        }
        val stored = resolver.query(uri, arrayOf(Media.DISPLAY_NAME), null, null, null)?.use {
            if (it.moveToFirst()) it.getString(0) else null
        } ?: name
        return UploadResult.Saved(stored, uri.toString())
    }

    private companion object {
        const val RELATIVE_PATH = "Pictures/NikonTether"
    }
}

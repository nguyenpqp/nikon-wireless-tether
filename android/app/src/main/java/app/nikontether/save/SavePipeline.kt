package app.nikontether.save

import app.nikontether.ftp.Upload
import java.io.File

/** Where finished photos go. */
interface Album {
    /** Display names in the album that start with [prefix], ignoring case; may include others. */
    fun namesStartingWith(prefix: String): Set<String>

    /** Stores [file] as [name]; the result carries the display name the album actually gave it. */
    fun add(name: String, file: File): UploadResult.Saved
}

class SavePipeline(private val album: Album) {
    /** Serialized so two uploads with the same name cannot both pick the same free name. */
    @Synchronized
    fun save(upload: Upload): UploadResult {
        val name = upload.name
        return try {
            when {
                !isJpegName(name) -> UploadResult.NotJpeg(name)
                // A .JPG with a bad start is a broken transfer, not another format, so the camera should send it again.
                !upload.complete || !startsWithJpegMarker(upload.file) || !endsWithJpegMarker(upload.file) ->
                    UploadResult.Truncated(name)
                else -> album.add(uniqueName(name, album.namesStartingWith(name.substringBeforeLast('.'))), upload.file)
            }
        } catch (e: Exception) {
            UploadResult.Failed(name, e)
        }
    }
}

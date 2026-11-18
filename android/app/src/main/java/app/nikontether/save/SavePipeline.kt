package app.nikontether.save

import app.nikontether.ftp.Upload
import java.io.File

/** Where finished photos go. [names] lists every display name the album already holds. */
interface Album {
    fun names(): Set<String>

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
                !upload.complete -> UploadResult.Truncated(name)
                !startsWithJpegMarker(upload.file) -> UploadResult.NotJpeg(name)
                !endsWithJpegMarker(upload.file) -> UploadResult.Truncated(name)
                else -> album.add(uniqueName(name, album.names()), upload.file)
            }
        } catch (e: Exception) {
            UploadResult.Failed(name, e)
        }
    }
}

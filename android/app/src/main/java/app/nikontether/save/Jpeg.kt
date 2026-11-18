package app.nikontether.save

import java.io.File
import java.io.RandomAccessFile

private const val TAIL_BYTES = 64

fun isJpegName(name: String): Boolean =
    name.substringAfterLast('.', "").lowercase() in setOf("jpg", "jpeg")

fun startsWithJpegMarker(file: File): Boolean {
    val head = ByteArray(2)
    val read = file.inputStream().use { it.read(head) }
    return read == 2 && head[0] == 0xFF.toByte() && head[1] == 0xD8.toByte()
}

/**
 * A camera that closes the data connection early looks like a finished upload,
 * so the end-of-image marker is the only completeness signal. Trailing zero padding is ignored, as on the PC.
 */
fun endsWithJpegMarker(file: File): Boolean {
    val tail = RandomAccessFile(file, "r").use { f ->
        val start = maxOf(0L, f.length() - TAIL_BYTES)
        ByteArray((f.length() - start).toInt()).also { f.seek(start); f.readFully(it) }
    }
    val end = tail.indexOfLast { it != 0.toByte() }
    return end >= 1 && tail[end - 1] == 0xFF.toByte() && tail[end] == 0xD9.toByte()
}

/** `DSC_0001.JPG` becomes `DSC_0001-1.JPG`, `-2`... until no name in [taken] matches, ignoring case like shared storage does. */
fun uniqueName(name: String, taken: Set<String>): String {
    val lowerTaken = taken.mapTo(HashSet()) { it.lowercase() }
    if (name.lowercase() !in lowerTaken) return name
    val dot = name.lastIndexOf('.').takeIf { it > 0 } ?: name.length
    val stem = name.substring(0, dot)
    val suffix = name.substring(dot)
    return generateSequence(1) { it + 1 }
        .map { "$stem-$it$suffix" }
        .first { it.lowercase() !in lowerTaken }
}

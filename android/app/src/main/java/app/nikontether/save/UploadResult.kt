package app.nikontether.save

/** What became of one upload. Only [Saved] reached the Gallery. */
sealed interface UploadResult {
    val name: String

    data class Saved(override val name: String, val uri: String) : UploadResult
    data class Truncated(override val name: String) : UploadResult
    data class NotJpeg(override val name: String) : UploadResult
    data class Failed(override val name: String, val error: Exception) : UploadResult
}

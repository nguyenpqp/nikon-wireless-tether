package app.nikontether.save

import app.nikontether.ftp.Upload
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.File
import java.io.IOException

class SavePipelineTest {
    @get:Rule
    val tmp = TemporaryFolder()

    private class FakeAlbum(existing: Set<String> = emptySet()) : Album {
        val photos = LinkedHashMap<String, ByteArray>().apply { existing.forEach { put(it, byteArrayOf()) } }
        var failWith: Exception? = null

        override fun namesStartingWith(prefix: String) = photos.keys.filterTo(HashSet()) { it.startsWith(prefix, ignoreCase = true) }

        override fun add(name: String, file: File): UploadResult.Saved {
            failWith?.let { throw it }
            photos[name] = file.readBytes()
            return UploadResult.Saved(name, "content://fake/$name")
        }
    }

    private val jpeg = byteArrayOf(0xFF.toByte(), 0xD8.toByte()) + ByteArray(1000) { (it % 251).toByte() } +
        byteArrayOf(0xFF.toByte(), 0xD9.toByte())

    private fun upload(name: String, bytes: ByteArray, complete: Boolean = true) =
        Upload(name, tmp.newFile().apply { writeBytes(bytes) }, complete)

    @Test
    fun `a complete JPEG is saved under the camera's name with its bytes`() {
        val album = FakeAlbum()
        val result = SavePipeline(album).save(upload("DSC_0001.JPG", jpeg))
        assertEquals(UploadResult.Saved("DSC_0001.JPG", "content://fake/DSC_0001.JPG"), result)
        assertTrue(album.photos.getValue("DSC_0001.JPG").contentEquals(jpeg))
    }

    @Test
    fun `the same name never overwrites and gets -1 then -2`() {
        val album = FakeAlbum()
        val pipeline = SavePipeline(album)
        val names = List(3) { (pipeline.save(upload("DSC_0001.JPG", jpeg)) as UploadResult.Saved).name }
        assertEquals(listOf("DSC_0001.JPG", "DSC_0001-1.JPG", "DSC_0001-2.JPG"), names)
    }

    @Test
    fun `names already in the album count whatever their case`() {
        val album = FakeAlbum(setOf("dsc_0001.jpg", "DSC_0001-1.jpg"))
        val result = SavePipeline(album).save(upload("DSC_0001.JPG", jpeg))
        assertEquals("DSC_0001-2.JPG", result.name)
    }

    @Test
    fun `a JPEG cut short never reaches the album`() {
        val album = FakeAlbum()
        val result = SavePipeline(album).save(upload("DSC_0002.JPG", jpeg.copyOf(jpeg.size / 2)))
        assertEquals(UploadResult.Truncated("DSC_0002.JPG"), result)
        assertTrue(album.photos.isEmpty())
    }

    @Test
    fun `zero padding after the end marker still counts as complete`() {
        val result = SavePipeline(FakeAlbum()).save(upload("DSC_0003.jpeg", jpeg + ByteArray(40)))
        assertTrue(result is UploadResult.Saved)
    }

    @Test
    fun `a transfer whose connection failed is discarded even if it happens to end in FFD9`() {
        val album = FakeAlbum()
        val result = SavePipeline(album).save(upload("DSC_0004.JPG", jpeg, complete = false))
        assertEquals(UploadResult.Truncated("DSC_0004.JPG"), result)
        assertTrue(album.photos.isEmpty())
    }

    @Test
    fun `files named as another format never reach the album`() {
        val album = FakeAlbum()
        assertEquals(UploadResult.NotJpeg("DSC_0005.NEF"), SavePipeline(album).save(upload("DSC_0005.NEF", jpeg)))
        assertTrue(album.photos.isEmpty())
    }

    @Test
    fun `a JPEG name with broken content counts as truncated so the camera resends it`() {
        val album = FakeAlbum()
        val pipeline = SavePipeline(album)
        assertEquals(UploadResult.Truncated("fake.JPG"), pipeline.save(upload("fake.JPG", "not a jpeg".toByteArray())))
        assertEquals(UploadResult.Truncated("empty.JPG"), pipeline.save(upload("empty.JPG", byteArrayOf())))
        assertTrue(album.photos.isEmpty())
    }

    @Test
    fun `an album error is reported, not thrown`() {
        val error = IOException("disk full")
        val album = FakeAlbum().apply { failWith = error }
        assertEquals(UploadResult.Failed("DSC_0006.JPG", error), SavePipeline(album).save(upload("DSC_0006.JPG", jpeg)))
    }
}

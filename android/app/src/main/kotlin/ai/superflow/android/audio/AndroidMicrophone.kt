package ai.superflow.android.audio

import android.Manifest.permission.RECORD_AUDIO
import android.content.Context
import android.content.pm.PackageManager.PERMISSION_GRANTED
import android.media.AudioAttributes
import android.media.AudioFocusRequest
import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioRecord
import android.media.MediaRecorder.AudioSource
import android.os.Handler
import android.os.Looper

/** The microphone of the phone. Other apps pause their sound while it is open, if Android allows it. */
class AndroidMicrophone private constructor(private val recorder: AudioRecord, private val focus: Focus) : Microphone {
  override fun read(block: ShortArray): Int = if (focus.lost) 0 else recorder.read(block, 0, block.size)

  override fun close() {
    try {
      recorder.stop()
    } catch (_: IllegalStateException) {
      // The system already took the microphone away.
    } finally {
      recorder.release()
      focus.close()
    }
  }

  /**
   * Audio focus is how apps agree on who may use the sound. A phone call takes it from everyone.
   *
   * Since Android 15, only an app that is on the screen or has a foreground service gets it. A
   * keyboard is neither, so a refusal is normal there, and the recording goes on without it.
   */
  private class Focus(private val manager: AudioManager) : AutoCloseable {
    @Volatile
    var lost = false
      private set

    private val request =
      AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT_EXCLUSIVE)
        .setAudioAttributes(
          AudioAttributes.Builder()
            .setUsage(AudioAttributes.USAGE_ASSISTANT)
            .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
            .build(),
        )
        .setOnAudioFocusChangeListener(::changed, Handler(Looper.getMainLooper()))
        .build()

    init {
      manager.requestAudioFocus(request)
    }

    private fun changed(change: Int) {
      if (change == AudioManager.AUDIOFOCUS_LOSS || change == AudioManager.AUDIOFOCUS_LOSS_TRANSIENT) lost = true
    }

    override fun close() {
      manager.abandonAudioFocusRequest(request)
    }
  }

  companion object {
    private val CALLS =
      setOf(AudioManager.MODE_RINGTONE, AudioManager.MODE_IN_CALL, AudioManager.MODE_IN_COMMUNICATION)

    /** Opens the microphone. Takes a moment, so do not call it on the main thread. */
    fun open(context: Context): AndroidMicrophone {
      if (context.checkSelfPermission(RECORD_AUDIO) != PERMISSION_GRANTED) {
        throw AudioCaptureException("SuperFlow may not use the microphone. Allow it in the app's settings.")
      }
      val manager = context.getSystemService(AudioManager::class.java)
      if (manager.mode in CALLS) throw AudioCaptureException("The microphone is in use by a call.")
      val focus = Focus(manager)
      var recorder: AudioRecord? = null
      try {
        recorder = createRecorder()
        recorder.startRecording()
        if (recorder.recordingState != AudioRecord.RECORDSTATE_RECORDING) {
          throw AudioCaptureException("Another app is using the microphone.")
        }
        return AndroidMicrophone(recorder, focus)
      } catch (error: Exception) {
        recorder?.release()
        focus.close()
        throw when (error) {
          is AudioCaptureException -> error
          // The user can take the permission back at any moment.
          is SecurityException -> AudioCaptureException("SuperFlow may not use the microphone.", error)
          else -> AudioCaptureException("The microphone does not work.", error)
        }
      }
    }

    @Throws(SecurityException::class)
    private fun createRecorder(): AudioRecord {
      val smallest =
        AudioRecord.getMinBufferSize(SAMPLE_RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
      // One second of room, so no sound is lost if the phone is busy.
      val recorder =
        AudioRecord.Builder()
          .setAudioSource(AudioSource.VOICE_RECOGNITION) // Without effects that make speech harder to recognize.
          .setAudioFormat(
            AudioFormat.Builder()
              .setSampleRate(SAMPLE_RATE)
              .setChannelMask(AudioFormat.CHANNEL_IN_MONO)
              .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
              .build(),
          )
          .setBufferSizeInBytes(maxOf(smallest, SAMPLE_RATE * 2))
          .build()
      if (recorder.state == AudioRecord.STATE_INITIALIZED) return recorder
      recorder.release()
      throw AudioCaptureException("The microphone does not work.")
    }
  }
}

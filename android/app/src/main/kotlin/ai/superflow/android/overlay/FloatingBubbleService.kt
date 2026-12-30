package ai.superflow.android.overlay

import android.annotation.SuppressLint
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.graphics.Color
import android.graphics.PixelFormat
import android.graphics.drawable.GradientDrawable
import android.os.Build
import android.os.IBinder
import android.view.Gravity
import android.view.MotionEvent
import android.view.View
import android.view.WindowManager
import android.widget.FrameLayout
import android.widget.ImageView
import android.widget.Toast
import androidx.core.app.NotificationCompat
import androidx.core.app.ServiceCompat
import ai.superflow.android.MainActivity
import ai.superflow.android.R
import ai.superflow.android.SuperFlowApplication
import ai.superflow.android.core.SpeechState
import ai.superflow.android.ime.PermissionsHelper
import kotlin.math.abs
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch

/**
 * Opt-in foreground overlay bubble shown when the main SuperFlow app is minimized.
 * Tap to record/stop: copies result to clipboard with a clear toast so users can paste
 * even when another keyboard (e.g. Gboard) is active. Drag to reposition along screen edges.
 */
class FloatingBubbleService : Service() {
  private val serviceScope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
  private var windowManager: WindowManager? = null
  private var bubbleView: View? = null
  private var bubbleBg: GradientDrawable? = null
  private var params: WindowManager.LayoutParams? = null

  override fun onBind(intent: Intent?): IBinder? = null

  override fun onCreate() {
    super.onCreate()
    if (!PermissionsHelper.canDrawOverlays(this) || !PermissionsHelper.hasMicPermission(this)) {
      stopSelf()
      return
    }
    if (!startForegroundNotification()) {
      stopSelf()
      return
    }
    attachBubble()
    observeControllerState()
  }

  override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
    if (intent?.action == ACTION_STOP) {
      stopSelf()
      return START_NOT_STICKY
    }
    if (!PermissionsHelper.canDrawOverlays(this) || !PermissionsHelper.hasMicPermission(this)) {
      stopSelf()
      return START_NOT_STICKY
    }
    return START_NOT_STICKY
  }

  private fun buildNotification(contentText: String): Notification {
    val openIntent = PendingIntent.getActivity(
      this,
      0,
      Intent(this, MainActivity::class.java).apply {
        addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)
      },
      PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
    )
    val stopIntent = PendingIntent.getService(
      this,
      1,
      Intent(this, FloatingBubbleService::class.java).apply { action = ACTION_STOP },
      PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
    )

    return NotificationCompat.Builder(this, CHANNEL_ID)
      .setSmallIcon(android.R.drawable.ic_btn_speak_now)
      .setContentTitle(getString(R.string.bubble_notif_title))
      .setContentText(contentText)
      .setContentIntent(openIntent)
      .addAction(android.R.drawable.ic_menu_close_clear_cancel, "Hide", stopIntent)
      .setOngoing(true)
      .setSilent(true)
      .build()
  }

  private fun startForegroundNotification(): Boolean {
    val manager = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
      val channel = NotificationChannel(
        CHANNEL_ID,
        getString(R.string.bubble_channel_name),
        NotificationManager.IMPORTANCE_LOW,
      ).apply {
        description = getString(R.string.bubble_channel_desc)
        setShowBadge(false)
      }
      manager.createNotificationChannel(channel)
    }

    val notification = buildNotification(getString(R.string.bubble_notif_text))
    val type = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
      ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE
    } else {
      0
    }
    return try {
      ServiceCompat.startForeground(this, NOTIFICATION_ID, notification, type)
      true
    } catch (_: SecurityException) {
      false
    }
  }

  private fun observeControllerState() {
    val controller = (application as SuperFlowApplication).container.dictationController ?: return
    val manager = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
    val strokePx = (2 * resources.displayMetrics.density).toInt()
    serviceScope.launch {
      controller.state.collect { state ->
        val (strokeHex, notifText) = when (state) {
          is SpeechState.Recording -> "#F87171" to "Listening…"
          is SpeechState.Transcribing -> "#F59E0B" to "Transcribing…"
          else -> "#2DD4BF" to getString(R.string.bubble_notif_text)
        }
        bubbleBg?.setStroke(strokePx, Color.parseColor(strokeHex))
        manager.notify(NOTIFICATION_ID, buildNotification(notifText))
      }
    }
  }

  @SuppressLint("ClickableViewAccessibility")
  private fun attachBubble() {
    val wm = getSystemService(Context.WINDOW_SERVICE) as WindowManager
    windowManager = wm
    val sizePx = (56 * resources.displayMetrics.density).toInt()
    val overlayType = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
      WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY
    } else {
      @Suppress("DEPRECATION")
      WindowManager.LayoutParams.TYPE_PHONE
    }

    val layoutParams = WindowManager.LayoutParams(
      sizePx,
      sizePx,
      overlayType,
      WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or WindowManager.LayoutParams.FLAG_LAYOUT_NO_LIMITS,
      PixelFormat.TRANSLUCENT,
    ).apply {
      gravity = Gravity.TOP or Gravity.END
      x = (12 * resources.displayMetrics.density).toInt()
      y = (220 * resources.displayMetrics.density).toInt()
    }
    params = layoutParams

    val bg = GradientDrawable().apply {
      shape = GradientDrawable.OVAL
      setColor(Color.parseColor("#141923"))
      setStroke((2 * resources.displayMetrics.density).toInt(), Color.parseColor("#2DD4BF"))
    }
    bubbleBg = bg

    val icon = ImageView(this).apply {
      setImageResource(android.R.drawable.ic_btn_speak_now)
      setColorFilter(Color.parseColor("#E8EEF5"))
      val pad = (14 * resources.displayMetrics.density).toInt()
      setPadding(pad, pad, pad, pad)
    }

    val root = FrameLayout(this).apply {
      background = bg
      elevation = 10 * resources.displayMetrics.density
      addView(icon, FrameLayout.LayoutParams(sizePx, sizePx))
    }

    var startX = 0
    var startY = 0
    var touchX = 0f
    var touchY = 0f
    var dragged = false

    root.setOnTouchListener { _, event ->
      when (event.action) {
        MotionEvent.ACTION_DOWN -> {
          startX = layoutParams.x
          startY = layoutParams.y
          touchX = event.rawX
          touchY = event.rawY
          dragged = false
          true
        }
        MotionEvent.ACTION_MOVE -> {
          val dx = (touchX - event.rawX).toInt()
          val dy = (event.rawY - touchY).toInt()
          if (abs(dx) > 8 || abs(dy) > 8) dragged = true
          layoutParams.x = (startX + dx).coerceAtLeast(0)
          layoutParams.y = (startY + dy).coerceAtLeast(48)
          wm.updateViewLayout(root, layoutParams)
          true
        }
        MotionEvent.ACTION_UP -> {
          if (!dragged) onBubbleTap()
          true
        }
        else -> false
      }
    }

    bubbleView = root
    wm.addView(root, layoutParams)
  }

  private fun onBubbleTap() {
    val controller = (application as SuperFlowApplication).container.dictationController ?: return
    serviceScope.launch {
      if (controller.state.value is SpeechState.Recording) {
        val text = controller.stopAndTranscribe()
        if (!text.isNullOrEmpty()) {
          val clipboard = getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
          clipboard.setPrimaryClip(ClipData.newPlainText("SuperFlow", text))
          Toast.makeText(this@FloatingBubbleService, "Copied to clipboard", Toast.LENGTH_SHORT).show()
        }
      } else if (controller.state.value !is SpeechState.Transcribing) {
        controller.startDictation()
      }
    }
  }

  override fun onDestroy() {
    (application as? SuperFlowApplication)?.container?.dictationController?.cancel()
    serviceScope.cancel()
    bubbleView?.let { view ->
      runCatching { windowManager?.removeView(view) }
    }
    bubbleView = null
    super.onDestroy()
  }

  companion object {
    const val ACTION_STOP = "ai.superflow.android.overlay.STOP"
    private const val CHANNEL_ID = "superflow_floating_bubble"
    private const val NOTIFICATION_ID = 4830

    fun start(context: Context) {
      if (!PermissionsHelper.canDrawOverlays(context) || !PermissionsHelper.hasMicPermission(context)) return
      val intent = Intent(context, FloatingBubbleService::class.java)
      if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
        context.startForegroundService(intent)
      } else {
        context.startService(intent)
      }
    }

    fun stop(context: Context) {
      context.stopService(Intent(context, FloatingBubbleService::class.java))
    }
  }
}

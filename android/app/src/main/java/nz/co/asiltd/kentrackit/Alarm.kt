package nz.co.asiltd.kentrackit

import android.app.Activity
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.graphics.Color
import android.graphics.Typeface
import android.media.AudioAttributes
import android.media.MediaPlayer
import android.media.RingtoneManager
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.VibrationEffect
import android.os.Vibrator
import android.view.Gravity
import android.view.WindowManager
import android.widget.Button
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat

/**
 * An emergency on the phone: a full-screen alarm and a looping alarm sound.
 *
 * Anyone can acknowledge it from here, which stops it on every screen and phone and records their
 * name. Only dispatchers and administrators can silence it on this phone alone ([Prefs.canSilence]);
 * a viewer has no way to make it go quiet unrecorded.
 */
object Alarm {
    const val ACTION_SILENCE = "nz.co.asiltd.kentrackit.SILENCE"
    const val ACTION_ACK = "nz.co.asiltd.kentrackit.ACK"
    private const val MAX_RING_MS = 5 * 60 * 1000L

    private var player: MediaPlayer? = null
    private val active = mutableSetOf<Int>()
    private val main = Handler(Looper.getMainLooper())

    fun noteId(alertId: Int) = 1000 + alertId

    @Synchronized
    fun raise(ctx: Context, alertId: Int, title: String, text: String) {
        val app = ctx.applicationContext
        active += alertId
        val full = PendingIntent.getActivity(
            app, alertId,
            Intent(app, AlarmActivity::class.java)
                .putExtra("title", title).putExtra("text", text).putExtra("id", alertId)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        // the test alarm (id 0) has nothing on the server to acknowledge, so anyone can silence that one
        val canSilence = alertId == 0 || Prefs(app).canSilence
        val open = PendingIntent.getActivity(
            app, if (canSilence) 0 else 2, Intent(app, MainActivity::class.java).putExtra("silence", canSilence)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        val silence = PendingIntent.getBroadcast(
            app, 1, Intent(app, AlarmReceiver::class.java).setAction(ACTION_SILENCE),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        val ack = PendingIntent.getBroadcast(
            app, 2000 + alertId, Intent(app, AlarmReceiver::class.java).setAction(ACTION_ACK).putExtra("id", alertId),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        val n = NotificationCompat.Builder(app, Channels.EMERGENCY)
            .setSmallIcon(R.drawable.ic_stat_kt)
            .setColor(0xFFDC2626.toInt())
            .setContentTitle(title)
            .setContentText(text)
            .setStyle(NotificationCompat.BigTextStyle().bigText(text))
            .setPriority(NotificationCompat.PRIORITY_MAX)
            .setCategory(NotificationCompat.CATEGORY_ALARM)
            .setVisibility(NotificationCompat.VISIBILITY_PUBLIC)
            .setFullScreenIntent(full, true)
            .setContentIntent(open)
            .setOngoing(true)
            .apply {
                if (alertId != 0) addAction(0, "Acknowledge", ack)
                if (canSilence) addAction(0, "Silence", silence)
                addAction(0, "Open map", open)
            }
            .build()
        try {
            NotificationManagerCompat.from(app).notify(noteId(alertId), n)
        } catch (e: SecurityException) {
            // notifications not allowed: the full-screen screen can still show
            app.startActivity(Intent(app, AlarmActivity::class.java)
                .putExtra("title", title).putExtra("text", text).putExtra("id", alertId)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
        }
        startSound(app)
    }

    @Synchronized
    fun startSound(ctx: Context) {
        if (player != null) return
        val uri = RingtoneManager.getDefaultUri(RingtoneManager.TYPE_ALARM)
            ?: RingtoneManager.getDefaultUri(RingtoneManager.TYPE_RINGTONE) ?: return
        try {
            player = MediaPlayer().apply {
                setAudioAttributes(AudioAttributes.Builder()
                    .setUsage(AudioAttributes.USAGE_ALARM)
                    .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION).build())
                setDataSource(ctx, uri)
                isLooping = true
                prepare()
                start()
            }
        } catch (e: Exception) {
            player = null
        }
        vibrator(ctx)?.let {
            val pattern = longArrayOf(0, 800, 400, 800, 400, 800, 1200)
            it.vibrate(VibrationEffect.createWaveform(pattern, 0))
        }
        main.postDelayed({ silence(ctx) }, MAX_RING_MS)
    }

    @Synchronized
    fun silence(ctx: Context) {
        player?.let {
            try { it.stop() } catch (e: Exception) { }
            it.release()
        }
        player = null
        vibrator(ctx)?.cancel()
        main.removeCallbacksAndMessages(null)
        // the test alarm (id 0) has nothing on the server to acknowledge it: silencing ends it
        NotificationManagerCompat.from(ctx).cancel(noteId(0))
        active -= 0
    }

    /**
     * Acknowledge the emergency on KenTrackIt as this person. That stops the alarm everywhere, this
     * phone included, and is recorded against their name. [done] hears whether it worked.
     */
    fun acknowledge(ctx: Context, alertId: Int, done: (Boolean) -> Unit = {}) {
        val app = ctx.applicationContext
        Thread({
            val ok = try {
                Api.request(app, "POST", "/api/alerts/$alertId/ack", "{\"note\":\"Emergency acknowledged on a phone\"}").code == 200
            } catch (e: Exception) {
                false
            }
            if (ok) acknowledged(app, alertId)
            main.post {
                if (!ok) Toast.makeText(app, "Couldn't acknowledge. Open the map and try there.", Toast.LENGTH_LONG).show()
                done(ok)
            }
        }, "kt-ack").start()
    }

    /** The emergency was acknowledged on KenTrackIt (by anyone): take it off this phone. */
    @Synchronized
    fun acknowledged(ctx: Context, alertId: Int) {
        NotificationManagerCompat.from(ctx).cancel(noteId(alertId))
        active -= alertId
        if (active.isEmpty()) silence(ctx)
    }

    /** Is a real emergency ringing (not just the test alarm)? */
    @Synchronized
    fun realAlarm(): Boolean = active.any { it != 0 }

    @Suppress("DEPRECATION")
    private fun vibrator(ctx: Context): Vibrator? = ctx.getSystemService(Context.VIBRATOR_SERVICE) as? Vibrator
}

class AlarmReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        when (intent.action) {
            // only offered to people who may silence; checked again here
            Alarm.ACTION_SILENCE -> if (Prefs(context).canSilence || !Alarm.realAlarm()) Alarm.silence(context)
            Alarm.ACTION_ACK -> {
                val pending = goAsync()      // keep the process alive while the request is made
                Alarm.acknowledge(context, intent.getIntExtra("id", 0)) { pending.finish() }
            }
        }
    }
}

/** Shown over the lock screen when an emergency comes in. */
class AlarmActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (Build.VERSION.SDK_INT >= 27) {
            setShowWhenLocked(true)
            setTurnScreenOn(true)
        } else {
            @Suppress("DEPRECATION")
            window.addFlags(WindowManager.LayoutParams.FLAG_SHOW_WHEN_LOCKED or WindowManager.LayoutParams.FLAG_TURN_SCREEN_ON)
        }
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        show(intent)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        show(intent)
    }

    private fun show(i: Intent) {
        val dp = resources.displayMetrics.density
        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER
            setBackgroundColor(Color.rgb(153, 27, 27))
            setPadding((28 * dp).toInt(), (48 * dp).toInt(), (28 * dp).toInt(), (48 * dp).toInt())
            fitsSystemWindows = true
        }
        fun text(s: String, size: Float, bold: Boolean = false) = TextView(this).apply {
            text = s
            textSize = size
            setTextColor(Color.WHITE)
            gravity = Gravity.CENTER
            if (bold) typeface = Typeface.DEFAULT_BOLD
            setPadding(0, (8 * dp).toInt(), 0, (8 * dp).toInt())
        }
        root.addView(text("EMERGENCY", 40f, true))
        root.addView(text(i.getStringExtra("title") ?: "", 24f, true))
        root.addView(text(i.getStringExtra("text") ?: "", 18f))
        fun button(label: String, onClick: () -> Unit) = Button(this).apply {
            text = label
            textSize = 18f
            setOnClickListener { onClick() }
            layoutParams = LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, (64 * dp).toInt()).apply {
                topMargin = (16 * dp).toInt()
            }
        }
        val id = i.getIntExtra("id", 0)
        val canSilence = id == 0 || Prefs(this).canSilence
        if (id != 0) {
            root.addView(button("Acknowledge") {
                Alarm.acknowledge(this, id) { ok -> if (ok) finish() }
            })
        }
        root.addView(button("Open the map") {
            if (canSilence) Alarm.silence(this)      // a viewer's alarm keeps sounding until it is acknowledged
            startActivity(Intent(this, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
            finish()
        })
        if (canSilence) {
            root.addView(button("Silence") {
                Alarm.silence(this)
                finish()
            })
        } else {
            root.addView(text("The alarm stops when the emergency is acknowledged.", 15f))
        }
        setContentView(root)
    }
}

/** Restarts the background watcher after the phone restarts or the app is updated. */
class BootReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        WatchService.sync(context)
    }
}

internal fun notificationsAllowed(ctx: Context): Boolean =
    ctx.getSystemService(NotificationManager::class.java).areNotificationsEnabled()

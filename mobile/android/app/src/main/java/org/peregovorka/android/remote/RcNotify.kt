package org.peregovorka.android.remote

import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import org.peregovorka.android.App
import org.peregovorka.android.MainActivity
import org.peregovorka.android.R

/**
 * Уведомления управления экраном: запрос «Разрешить управление?» (всплывает сверху, отвечается кнопками «Да» / «Нет», не уводя из показываемого приложения)
 * и «Экраном управляет …» с кнопкой «Забрать управление», пока управление действует.
 */
object RcNotify {
    const val CHANNEL_ASK = "rc_ask"
    const val CHANNEL_ACTIVE = "rc_active"
    const val ACTION_YES = "org.peregovorka.android.RC_YES"
    const val ACTION_NO = "org.peregovorka.android.RC_NO"
    const val ACTION_STOP = "org.peregovorka.android.RC_STOP"
    /** «Да», когда служба управления ещё не включена: открывается приложение, затем настройки специальных возможностей. */
    const val ACTION_SETUP = "org.peregovorka.android.RC_SETUP"
    private const val ID_ASK = 4101
    private const val ID_ACTIVE = 4102

    fun channels(ctx: Context) {
        val nm = ctx.getSystemService(NotificationManager::class.java)
        nm.createNotificationChannel(NotificationChannel(CHANNEL_ASK, "Запросы управления экраном", NotificationManager.IMPORTANCE_HIGH).apply {
            description = "Участник встречи просит управлять экраном, который вы показываете."; setShowBadge(false)
        })
        nm.createNotificationChannel(NotificationChannel(CHANNEL_ACTIVE, "Управление экраном", NotificationManager.IMPORTANCE_LOW).apply {
            description = "Кто управляет экраном и кнопка «Забрать управление»."; setShowBadge(false)
        })
    }

    private fun broadcast(ctx: Context, action: String) =
        PendingIntent.getBroadcast(ctx, action.hashCode(), Intent(ctx, RcReceiver::class.java).setAction(action), PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)

    fun ask(ctx: Context, name: String, serviceReady: Boolean, timeoutMs: Long) {
        val yes = if (serviceReady) broadcast(ctx, ACTION_YES)
        else PendingIntent.getActivity(ctx, ACTION_SETUP.hashCode(), Intent(ctx, MainActivity::class.java).setAction(ACTION_SETUP).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK), PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        val text = if (serviceReady) "$name сможет нажимать и листать на показываемом экране. Забрать управление — в уведомлении."
        else "$name сможет нажимать и листать на показываемом экране. После «Да» включите «Peregovorka — управление экраном» в настройках (один раз)."
        post(ctx, ID_ASK, NotificationCompat.Builder(ctx, CHANNEL_ASK).setSmallIcon(R.drawable.ic_pointer)
            .setContentTitle("Разрешить управление экраном?").setContentText(name).setStyle(NotificationCompat.BigTextStyle().bigText(text))
            .setPriority(NotificationCompat.PRIORITY_HIGH).setCategory(NotificationCompat.CATEGORY_CALL).setAutoCancel(true).setTimeoutAfter(timeoutMs)
            .setDeleteIntent(broadcast(ctx, ACTION_NO))
            .addAction(0, "Нет", broadcast(ctx, ACTION_NO)).addAction(0, "Да", yes).build())
    }

    fun active(ctx: Context, name: String) {
        cancelAsk(ctx)
        post(ctx, ID_ACTIVE, NotificationCompat.Builder(ctx, CHANNEL_ACTIVE).setSmallIcon(R.drawable.ic_pointer)
            .setContentTitle("Экраном управляет $name").setContentText("Нажмите «Забрать управление», чтобы прекратить.")
            .setOngoing(true).setOnlyAlertOnce(true).setCategory(NotificationCompat.CATEGORY_STATUS)
            .addAction(0, "Забрать управление", broadcast(ctx, ACTION_STOP)).build())
    }

    fun cancelAsk(ctx: Context) = NotificationManagerCompat.from(ctx).cancel(ID_ASK)
    fun clear(ctx: Context) { NotificationManagerCompat.from(ctx).cancel(ID_ASK); NotificationManagerCompat.from(ctx).cancel(ID_ACTIVE) }

    private fun post(ctx: Context, id: Int, n: android.app.Notification) {
        // без разрешения на уведомления (Android 13+) запрос виден только внутри приложения — карточкой на экране встречи
        if (android.os.Build.VERSION.SDK_INT >= 33 && ctx.checkSelfPermission(android.Manifest.permission.POST_NOTIFICATIONS) != android.content.pm.PackageManager.PERMISSION_GRANTED) return
        runCatching { NotificationManagerCompat.from(ctx).notify(id, n) }
    }
}

/** Кнопки уведомлений: «Да», «Нет», «Забрать управление». Только внутри приложения (exported=false). */
class RcReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val calls = App.instance.calls
        when (intent.action) {
            RcNotify.ACTION_YES -> calls.rcChoose(true)
            RcNotify.ACTION_NO -> calls.rcChoose(false)
            RcNotify.ACTION_STOP -> calls.rcStopHost()
        }
    }
}

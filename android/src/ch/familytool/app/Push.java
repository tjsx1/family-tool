package ch.familytool.app;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.job.JobInfo;
import android.app.job.JobParameters;
import android.app.job.JobScheduler;
import android.app.job.JobService;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.os.SystemClock;
import android.util.Log;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/** Holt Meldungen vom Family Tool und zeigt sie an: gleich nach einer Zahlung (Outbox) und sonst stündlich. Ohne Google-Dienst. */
public class Push extends JobService {
    static final String OPEN = "ch.familytool.app.OPEN";
    private static final int JOB = 2;
    private static final Object LOCK = new Object();
    private static final long PATIENCE_MS = 3 * 60_000L;   // der Server gibt nach zweieinhalb Minuten auf
    private static boolean running, again;

    static SharedPreferences prefs(Context c) { return c.getSharedPreferences("push", MODE_PRIVATE); }

    static boolean enabled(Context c) { return c.getSystemService(NotificationManager.class).areNotificationsEnabled(); }

    /** Jede Art lässt sich in den Android-Einstellungen einzeln ausschalten. */
    static void channels(Context c) {
        NotificationManager m = c.getSystemService(NotificationManager.class);
        m.createNotificationChannel(new NotificationChannel("zahlung", "Nach jeder Zahlung", NotificationManager.IMPORTANCE_DEFAULT));
        m.createNotificationChannel(new NotificationChannel("offen", "Erinnerungen und zu Erledigendes", NotificationManager.IMPORTANCE_DEFAULT));
        m.createNotificationChannel(new NotificationChannel("woche", "Stand der Karten am Sonntag", NotificationManager.IMPORTANCE_DEFAULT));
    }

    static void plan(Context c) {
        try {
            JobScheduler s = c.getSystemService(JobScheduler.class);
            if (s.getPendingJob(JOB) != null) return;   // neu planen setzt die Stunde zurück
            s.schedule(new JobInfo.Builder(JOB, new ComponentName(c, Push.class)).setPeriodic(60 * 60_000L)
                .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY).setPersisted(true).build());
        } catch (RuntimeException e) { Log.e("FamilyTool", "Abholen nicht geplant", e); }
    }

    @Override public boolean onStartJob(JobParameters p) {
        new Thread(() -> { fetch(this); jobFinished(p, false); }).start();
        return true;
    }

    @Override public boolean onStopJob(JobParameters p) { return false; }

    /**
     * Nicht auf dem Haupt-Thread aufrufen. Schreibt Qwen noch am Spruch, fragt das Handy alle paar Sekunden nach.
     * Läuft schon eine Abfrage, hängt sie eine Runde an, statt dass zwei nebeneinander dasselbe anzeigen.
     */
    static void fetch(Context c) {
        synchronized (LOCK) { if (running) { again = true; return; } running = true; }
        long end = SystemClock.elapsedRealtime() + PATIENCE_MS;
        boolean pending = false;
        for (;;) {
            // Kurzer Aussetzer, während Qwen schreibt: pending bleibt, also gleich nochmals.
            try { pending = enabled(c) && round(c); } catch (IOException | JSONException | RuntimeException e) { Log.w("FamilyTool", "Meldungen nicht abgeholt", e); }
            pending = pending && SystemClock.elapsedRealtime() < end;
            synchronized (LOCK) {
                if (!pending && !again) { running = false; return; }
                again = false;
            }
            if (pending) SystemClock.sleep(3_000);
        }
    }

    /** Eine Abfrage. true, wenn noch etwas in Arbeit ist. */
    private static boolean round(Context c) throws IOException, JSONException {
        JSONObject got = new JSONObject(get("api/push?wait=true&after=" + prefs(c).getLong("letzte", -1)));
        JSONArray items = got.getJSONArray("items");
        channels(c);
        for (int i = 0; i < items.length(); i++) show(c, items.getJSONObject(i));
        prefs(c).edit().putLong("letzte", got.getLong("last")).commit();
        return got.optBoolean("pending");
    }

    private static void show(Context c, JSONObject m) throws JSONException {
        int id = (int) m.getLong("id");
        String text = m.getString("text");
        Intent open = new Intent(c, MainActivity.class).setAction(OPEN).putExtra("page", m.getString("page")).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        c.getSystemService(NotificationManager.class).notify(id, new Notification.Builder(c, m.getString("channel"))
            .setSmallIcon(R.drawable.note).setColor(c.getColor(R.color.brand)).setContentTitle(m.getString("title")).setContentText(text)
            .setStyle(new Notification.BigTextStyle().bigText(text)).setAutoCancel(true)
            .setContentIntent(PendingIntent.getActivity(c, id, open, PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE)).build());
    }

    private static String get(String path) throws IOException {
        HttpURLConnection h = (HttpURLConnection) new URL(MainActivity.HOME + path).openConnection();
        try {
            h.setConnectTimeout(15_000);
            h.setReadTimeout(30_000);
            h.setInstanceFollowRedirects(false);
            if (h.getResponseCode() != 200) throw new IOException("Status " + h.getResponseCode());
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] part = new byte[8192];
            try (InputStream in = h.getInputStream()) { for (int n; (n = in.read(part)) > 0; ) out.write(part, 0, n); }
            return out.toString("UTF-8");
        } finally { h.disconnect(); }
    }
}

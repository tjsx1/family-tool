package ch.familytool.app;

import android.app.Notification;
import android.content.ComponentName;
import android.content.Context;
import android.content.SharedPreferences;
import android.os.Bundle;
import android.provider.Settings;
import android.service.notification.NotificationListenerService;
import android.service.notification.StatusBarNotification;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.regex.Pattern;
import org.json.JSONException;
import org.json.JSONObject;

/**
 * Liest Zahlungsmeldungen von Google Pay, TWINT und UBS mit. Android zeigt diesem Dienst alle Meldungen des Handys,
 * darum wird hier zuerst nach der App gefiltert: von anderen Apps wird nichts gelesen, gespeichert oder verschickt.
 */
public class Listener extends NotificationListenerService {
    static final String[] APPS = {"google", "twint", "ubs"};
    private static final Pattern AMOUNT = Pattern.compile("(CHF|Fr\\.|EUR|€|USD|\\$|GBP|£)\\s*[-–+]?\\s*\\d|\\d\\s*(CHF|Franken|EUR|€|USD|GBP|£)", Pattern.CASE_INSENSITIVE);

    /** Welche der drei Apps, sonst null. */
    private static String appOf(String pkg) {
        switch (pkg) {
            case "com.google.android.apps.walletnfcrel":
            case "com.google.android.gms": return "google";      // früher meldeten die Play-Dienste die Zahlungen
            case "com.ubs.Paymit.android": return "twint";
            case "com.ubs.swidKXJ.android": return "ubs";
            default: return null;
        }
    }

    static SharedPreferences stats(Context c) { return c.getSharedPreferences("meldungen", MODE_PRIVATE); }

    static boolean allowed(Context c) {
        String all = Settings.Secure.getString(c.getContentResolver(), "enabled_notification_listeners");
        if (all != null) for (String one : all.split(":")) if (new ComponentName(c, Listener.class).equals(ComponentName.unflattenFromString(one))) return true;
        return false;
    }

    /** Nach dem Einschalten oder einem Neustart: was noch in der Leiste steht, nachholen. Doppeltes erkennt der Server am Schlüssel. */
    @Override public void onListenerConnected() {
        try {
            StatusBarNotification[] now = getActiveNotifications();
            if (now != null) for (StatusBarNotification n : now) take(n);
        } catch (RuntimeException e) { /* Dienst gerade wieder getrennt */ }
        Outbox.send(this);
        Push.plan(this);
    }

    @Override public void onNotificationPosted(StatusBarNotification n) {
        if (take(n)) Outbox.send(this);
    }

    private boolean take(StatusBarNotification s) {
        String app = appOf(s.getPackageName());
        if (app == null) return false;
        Notification n = s.getNotification();
        if (s.isOngoing() || (n.flags & Notification.FLAG_GROUP_SUMMARY) != 0) return false;
        Bundle x = n.extras;
        String title = text(x, Notification.EXTRA_TITLE), small = text(x, Notification.EXTRA_TEXT), big = text(x, Notification.EXTRA_BIG_TEXT);
        String body = big.contains(small) ? big : small + "\n" + big;
        boolean amount = AMOUNT.matcher(title + "\n" + body).find();
        // Die Play-Dienste melden auch vieles andere: von ihnen nur Meldungen mit Betrag, ohne Zähler.
        if (!amount && s.getPackageName().equals("com.google.android.gms")) return false;
        SharedPreferences p = stats(this);
        long at = n.when > 1_700_000_000_000L && n.when <= s.getPostTime() ? n.when : s.getPostTime();
        try {
            String key = hash(s.getKey() + "\n" + at + "\n" + title + "\n" + body);
            if (key.equals(p.getString(app + ".key", ""))) return false;
            // Ohne Betrag bleibt der Text auf dem Handy, gezählt wird nur, dass etwas kam.
            String counter = app + (amount ? ".gesendet" : ".ohne");
            p.edit().putString(app + ".key", key).putInt(counter, p.getInt(counter, 0) + 1).apply();
            if (!amount) return false;
            Outbox.add(this, new JSONObject().put("key", key).put("app", app).put("title", cut(title, 300)).put("text", cut(body, 2000)).put("at", at));
            return true;
        } catch (java.io.IOException | JSONException | java.security.GeneralSecurityException e) { return false; }
    }

    private static String text(Bundle x, String name) {
        CharSequence t = x.getCharSequence(name);
        return t == null ? "" : t.toString().trim();
    }

    private static String cut(String s, int most) { return s.length() <= most ? s : s.substring(0, most); }

    private static String hash(String s) throws java.security.GeneralSecurityException {
        StringBuilder out = new StringBuilder();
        for (byte b : MessageDigest.getInstance("SHA-256").digest(s.getBytes(StandardCharsets.UTF_8))) out.append(String.format("%02x", b));
        return out.toString();
    }
}

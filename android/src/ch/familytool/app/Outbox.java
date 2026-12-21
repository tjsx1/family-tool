package ch.familytool.app;

import android.app.job.JobInfo;
import android.app.job.JobParameters;
import android.app.job.JobScheduler;
import android.app.job.JobService;
import android.content.ComponentName;
import android.content.Context;
import android.util.Log;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/** Zahlungsmeldungen warten hier als kleine Dateien, bis das Family Tool erreichbar ist (Tailscale kann aus sein). */
public class Outbox extends JobService {
    private static final int JOB = 1, BATCH = 25, MOST = 1000;
    private static final Object LOCK = new Object();

    private static File folder(Context c) { return new File(c.getFilesDir(), "meldungen"); }

    private static File[] waiting(Context c) {
        File[] all = folder(c).listFiles((d, name) -> name.endsWith(".json"));
        if (all == null) return new File[0];
        Arrays.sort(all, (a, b) -> Long.compare(a.lastModified(), b.lastModified()));
        return all;
    }

    static int count(Context c) { return waiting(c).length; }

    static void add(Context c, JSONObject notice) throws IOException, JSONException {
        File dir = folder(c);
        dir.mkdirs();
        if (count(c) >= MOST) return;
        // Erst fertig schreiben, dann umbenennen: der Versand sieht nie eine halbe Datei.
        File part = new File(dir, notice.getString("key") + ".part"), done = new File(dir, notice.getString("key") + ".json");
        try (OutputStream out = new FileOutputStream(part)) { out.write(notice.toString().getBytes(StandardCharsets.UTF_8)); }
        if (!part.renameTo(done)) throw new IOException("Umbenennen");
    }

    /** Startet den Versand, sobald Netz da ist. Schlägt er fehl, versucht es Android später wieder. */
    static void send(Context c) {
        if (count(c) == 0) return;
        try {
            c.getSystemService(JobScheduler.class).schedule(new JobInfo.Builder(JOB, new ComponentName(c, Outbox.class))
                .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY).setBackoffCriteria(5 * 60_000L, JobInfo.BACKOFF_POLICY_LINEAR).build());
        } catch (RuntimeException e) {
            // Die Meldung liegt schon als Datei da: ein Absturz hier käme bei jedem Start wieder. «Wartend» auf der Seite Meldungen zeigt den Stau.
            Log.e("FamilyTool", "Versand nicht geplant", e);
        }
    }

    @Override public boolean onStartJob(JobParameters p) {
        new Thread(() -> {
            boolean ok;
            synchronized (LOCK) { ok = flush(); }
            if (ok) Push.fetch(this);   // die Antwort auf die Zahlung: wie steht die Karte jetzt?
            jobFinished(p, !ok);
        }).start();
        return true;
    }

    @Override public boolean onStopJob(JobParameters p) { return true; }

    private boolean flush() {
        for (File[] all = waiting(this); all.length > 0; all = waiting(this)) {
            List<File> batch = new ArrayList<>();
            JSONArray items = new JSONArray();
            for (File f : all) {
                if (batch.size() == BATCH) break;
                try {
                    items.put(new JSONObject(new String(Files.readAllBytes(f.toPath()), StandardCharsets.UTF_8)));
                    batch.add(f);
                } catch (IOException | JSONException e) { f.delete(); }
            }
            if (batch.isEmpty()) return true;
            int status;
            try { status = post(new JSONObject().put("items", items).toString()); } catch (IOException | JSONException e) { return false; }
            // 422: der Server versteht sie nie, sonst blieben alle späteren Meldungen dahinter stecken.
            if (status != 200 && status != 422) return false;
            for (File f : batch) if (!f.delete()) return false;
        }
        return true;
    }

    private static int post(String body) throws IOException {
        HttpURLConnection c = (HttpURLConnection) new URL(MainActivity.HOME + "api/notices").openConnection();
        try {
            c.setConnectTimeout(15_000);
            c.setReadTimeout(30_000);
            c.setInstanceFollowRedirects(false);
            c.setRequestMethod("POST");
            c.setDoOutput(true);
            c.setRequestProperty("Content-Type", "application/json");
            try (OutputStream out = c.getOutputStream()) { out.write(body.getBytes(StandardCharsets.UTF_8)); }
            return c.getResponseCode();
        } finally { c.disconnect(); }
    }
}

package ch.familytool.app;

import android.Manifest;
import android.app.Activity;
import android.content.ActivityNotFoundException;
import android.content.ClipData;
import android.content.ComponentName;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.database.Cursor;
import android.graphics.Bitmap;
import android.graphics.Color;
import android.graphics.ImageDecoder;
import android.net.Uri;
import android.os.Bundle;
import android.os.Message;
import android.os.SystemClock;
import android.provider.MediaStore;
import android.provider.OpenableColumns;
import android.provider.Settings;
import android.view.Gravity;
import android.view.View;
import android.webkit.PermissionRequest;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.Toast;
import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Locale;
import org.json.JSONArray;
import org.json.JSONObject;

/** Zeigt das Family Tool. Die Anmeldung macht Tailscale, die App speichert keine Zugangsdaten. */
public class MainActivity extends Activity {
    static final String HOME = "https://family-tool.example.ts.net:8444/";
    private static final String TAILSCALE = "com.tailscale.ipn";
    private static final String FILES = "ch.familytool.app.files", INBOX = "/app-eingang/", NOTICES = "/app-meldungen/";
    private static final int PICK = 1, CAMERA = 2, PUSH = 3;
    private static final long STALE_MS = 4 * 60 * 60 * 1000L;

    private WebView web;
    private LinearLayout problem;
    private TextView problemText;
    private ValueCallback<Uri[]> picked;
    private Uri photo;
    private PermissionRequest wantsCamera;
    private volatile List<Uri> inbox = new ArrayList<>();
    private boolean failed;
    private long left;

    @Override protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        if (saved == null) clear(Files.folder(this));   // Dokumente vom letzten Mal nicht auf dem Handy liegen lassen
        web = new WebView(this);
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setSupportMultipleWindows(true);
        s.setMediaPlaybackRequiresUserGesture(false);   // Sucher beim Scannen
        s.setAllowFileAccess(false);
        s.setAllowContentAccess(false);
        s.setUserAgentString(s.getUserAgentString() + " FamilyToolApp/7");
        web.setWebViewClient(new Client());
        web.setWebChromeClient(new Chrome());
        web.setDownloadListener((url, agent, disposition, type, size) -> open(Uri.parse(url)));
        FrameLayout root = new FrameLayout(this);
        root.addView(web);
        root.addView(buildProblem());
        setContentView(root);
        String inboxPage = saved == null ? receive(getIntent()) : null;
        if (inboxPage != null) web.loadUrl(inboxPage);
        else if (saved == null || web.restoreState(saved) == null) web.loadUrl(HOME);
    }

    @Override protected void onNewIntent(Intent i) {
        super.onNewIntent(i);
        String page = receive(i);
        if (page != null) web.loadUrl(page);
    }

    /** Merkt sich geteilte Dateien. Die Webseite holt sie unter /app-eingang/ ab und fragt, bevor etwas hochgeladen wird. */
    private String receive(Intent i) {
        if (i == null || (i.getFlags() & Intent.FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY) != 0) return null;
        if (Push.OPEN.equals(i.getAction())) {
            // Auch fremde Apps können das schicken: nur ein einfacher Seitenname kommt durch.
            String page = i.getStringExtra("page");
            return page != null && page.matches("[a-z]{1,20}") ? HOME + "#" + page : null;
        }
        List<Uri> all = new ArrayList<>();
        if (Intent.ACTION_VIEW.equals(i.getAction())) all.add(i.getData());
        else if (Intent.ACTION_SEND.equals(i.getAction())) all.add((Uri) i.getParcelableExtra(Intent.EXTRA_STREAM));
        else if (Intent.ACTION_SEND_MULTIPLE.equals(i.getAction())) { List<Uri> many = i.getParcelableArrayListExtra(Intent.EXTRA_STREAM); if (many != null) all.addAll(many); }
        else return null;
        List<Uri> good = new ArrayList<>();
        // Nur fremde Inhalte: file:// oder die eigene Ablage könnten uns private Dateien unterschieben.
        for (Uri u : all) if (u != null && "content".equals(u.getScheme()) && !FILES.equals(u.getAuthority()) && good.size() < 60) good.add(u);
        if (good.isEmpty()) { toast("Diese Datei kann das Family Tool nicht übernehmen."); return null; }
        inbox = good;
        return HOME + "#dokumente/eingang-" + System.currentTimeMillis();
    }

    private String nameOf(Uri u) {
        try (Cursor c = getContentResolver().query(u, new String[] {OpenableColumns.DISPLAY_NAME}, null, null, null)) {
            if (c != null && c.moveToFirst() && c.getString(0) != null) return c.getString(0);
        } catch (RuntimeException e) { /* manche Apps verraten keinen Namen */ }
        return "Dokument";
    }

    private String typeOf(Uri u) {
        String t = null;
        try { t = getContentResolver().getType(u); } catch (RuntimeException e) { /* dann nach dem Namen */ }
        if (t != null && (t.equals("application/pdf") || t.startsWith("image/"))) return t;
        return nameOf(u).toLowerCase(Locale.ROOT).endsWith(".pdf") ? "application/pdf" : "image/*";
    }

    /** Antwort auf /app-eingang/ (Liste) und /app-eingang/0 (Datei). Läuft in einem Hintergrund-Thread der WebView. */
    private WebResourceResponse inboxAnswer(String path) {
        List<Uri> now = inbox;
        try {
            String rest = path.substring(INBOX.length());
            if (rest.isEmpty()) {
                JSONArray list = new JSONArray();
                for (Uri u : now) list.put(new JSONObject().put("name", nameOf(u)).put("type", typeOf(u)));
                return new WebResourceResponse("application/json", "utf-8", new ByteArrayInputStream(list.toString().getBytes(StandardCharsets.UTF_8)));
            }
            Uri u = now.get(Integer.parseInt(rest));
            String type = typeOf(u);
            if (!type.equals("application/pdf") && !type.equals("image/jpeg") && !type.equals("image/png") && !type.equals("image/webp")) {
                // Zum Beispiel HEIC: das kann nur Android selbst lesen.
                Bitmap b = ImageDecoder.decodeBitmap(ImageDecoder.createSource(getContentResolver(), u), (d, info, s) -> {
                    d.setAllocator(ImageDecoder.ALLOCATOR_SOFTWARE);
                    int big = Math.max(info.getSize().getWidth(), info.getSize().getHeight());
                    if (big > 3500) d.setTargetSize(Math.max(1, info.getSize().getWidth() * 3500 / big), Math.max(1, info.getSize().getHeight() * 3500 / big));
                });
                ByteArrayOutputStream out = new ByteArrayOutputStream();
                b.compress(Bitmap.CompressFormat.JPEG, 93, out);
                return new WebResourceResponse("image/jpeg", null, new ByteArrayInputStream(out.toByteArray()));
            }
            InputStream in = getContentResolver().openInputStream(u);
            if (in != null) return new WebResourceResponse(type, null, in);
        } catch (java.io.IOException | RuntimeException | org.json.JSONException e) { /* unten */ }
        return new WebResourceResponse("text/plain", "utf-8", 404, "Not Found", new HashMap<>(), new ByteArrayInputStream(new byte[0]));
    }

    /** Stand der Zahlungsmeldungen für die Seite «Meldungen», und die zwei Wege in die Android-Einstellungen. */
    private WebResourceResponse noticesAnswer(String path) {
        String what = path.substring(NOTICES.length());
        JSONObject out = new JSONObject();
        try {
            if (what.equals("erlauben")) {
                Intent all = new Intent(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS);
                Intent own = new Intent("android.settings.NOTIFICATION_LISTENER_DETAIL_SETTINGS")
                    .putExtra("android.provider.extra.NOTIFICATION_LISTENER_COMPONENT_NAME", new ComponentName(this, Listener.class).flattenToString());
                runOnUiThread(() -> { try { startActivity(own); } catch (ActivityNotFoundException | SecurityException e) { start(all, "Einstellungen lassen sich nicht öffnen"); } });
            } else if (what.equals("app-info")) {
                runOnUiThread(() -> start(new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.fromParts("package", getPackageName(), null)), "Einstellungen lassen sich nicht öffnen"));
            } else if (what.equals("push-erlauben")) runOnUiThread(this::allowPush);
            else if (what.equals("push-einstellungen")) runOnUiThread(this::pushSettings);
            else if (what.equals("push-holen")) {
                // Nicht hier warten: das hielte die Webseite auf, bis Qwen fertig ist.
                new Thread(() -> Push.fetch(getApplicationContext())).start();
                out.put("fetched", Push.enabled(this));
            }
            JSONObject apps = new JSONObject();
            for (String a : Listener.APPS) apps.put(a, new JSONObject().put("sent", Listener.stats(this).getInt(a + ".gesendet", 0)).put("silent", Listener.stats(this).getInt(a + ".ohne", 0)));
            out.put("push", Push.enabled(this)).put("allowed", Listener.allowed(this)).put("waiting", Outbox.count(this)).put("apps", apps);
        } catch (org.json.JSONException e) { /* leere Antwort */ }
        java.util.Map<String, String> fresh = new HashMap<>();
        fresh.put("Cache-Control", "no-store");
        return new WebResourceResponse("application/json", "utf-8", 200, "OK", fresh, new ByteArrayInputStream(out.toString().getBytes(StandardCharsets.UTF_8)));
    }

    /** Android fragt höchstens zweimal. Danach geht es nur noch über die Einstellungen. */
    private void allowPush() {
        android.content.SharedPreferences p = Push.prefs(this);
        if (android.os.Build.VERSION.SDK_INT >= 33 && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
            && (!p.getBoolean("gefragt", false) || shouldShowRequestPermissionRationale(Manifest.permission.POST_NOTIFICATIONS))) {
            p.edit().putBoolean("gefragt", true).apply();
            requestPermissions(new String[] {Manifest.permission.POST_NOTIFICATIONS}, PUSH);
        } else pushSettings();
    }

    private void pushSettings() {
        Push.channels(this);
        start(new Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS).putExtra(Settings.EXTRA_APP_PACKAGE, getPackageName()), "Einstellungen lassen sich nicht öffnen");
    }

    @Override protected void onSaveInstanceState(Bundle out) { super.onSaveInstanceState(out); web.saveState(out); }

    @Override protected void onPause() { super.onPause(); left = SystemClock.elapsedRealtime(); }

    @Override protected void onResume() {
        super.onResume();
        Outbox.send(this);   // Tailscale ist jetzt wohl an
        Push.plan(this);
        // Gerade erlaubt: Nummer der letzten Meldung holen, ab da wird angezeigt.
        if (Push.enabled(this) && !Push.prefs(this).contains("letzte")) new Thread(() -> Push.fetch(getApplicationContext())).start();
        // Nach einem Fehler (meist war Tailscale aus) oder nach Stunden im Hintergrund frisch laden.
        if (failed || (left > 0 && SystemClock.elapsedRealtime() - left > STALE_MS)) reload();
    }

    @Override protected void onDestroy() { web.destroy(); super.onDestroy(); }

    @Override public void onBackPressed() {
        if (!failed && web.canGoBack()) web.goBack(); else super.onBackPressed();
    }

    private void reload() {
        failed = false;
        String at = web.getUrl();
        if (at != null && inside(Uri.parse(at))) web.reload(); else web.loadUrl(HOME);
    }

    private static boolean inside(Uri u) {
        Uri home = Uri.parse(HOME);
        return "https".equals(u.getScheme()) && home.getHost().equals(u.getHost()) && home.getPort() == u.getPort();
    }

    /** Dokumente und fremde Seiten gehören nicht in diese Ansicht. */
    private void open(Uri u) {
        if (inside(u)) {
            if (u.getPath() != null && u.getPath().startsWith("/api/")) fetch(u); else web.loadUrl(u.toString());
        } else if ("https".equals(u.getScheme()) || "http".equals(u.getScheme()) || "mailto".equals(u.getScheme()) || "tel".equals(u.getScheme())) {
            start(new Intent(Intent.ACTION_VIEW, u), "Keine passende App gefunden");
        }
    }

    private void start(Intent i, String otherwise) {
        try { startActivity(i); } catch (ActivityNotFoundException | SecurityException e) { toast(otherwise); }
    }

    /** Öffnet ein Dokument in einer anderen App. Das Family Tool bietet sich selbst auch als PDF-App an und darf hier nicht erscheinen. */
    private void show(Intent i, String otherwise) {
        ResolveInfo usual = getPackageManager().resolveActivity(i, PackageManager.MATCH_DEFAULT_ONLY);
        List<String> others = new ArrayList<>();
        for (ResolveInfo r : getPackageManager().queryIntentActivities(i, PackageManager.MATCH_DEFAULT_ONLY))
            if (!getPackageName().equals(r.activityInfo.packageName)) others.add(r.activityInfo.packageName);
        if (others.isEmpty()) toast(otherwise);
        else if (usual != null && others.contains(usual.activityInfo.packageName)) start(i, otherwise);   // die gewählte Standard-App
        else if (others.size() == 1) start(i.setPackage(others.get(0)), otherwise);
        else start(Intent.createChooser(i, null).putExtra(Intent.EXTRA_EXCLUDE_COMPONENTS, new ComponentName[] {getComponentName()}), otherwise);
    }

    private void toast(String text) { Toast.makeText(this, text, Toast.LENGTH_LONG).show(); }

    /** WebView kann keine PDFs anzeigen: herunterladen und in der PDF-App öffnen. */
    private void fetch(Uri u) {
        toast("Dokument wird geöffnet …");
        new Thread(() -> {
            HttpURLConnection c = null;
            try {
                c = (HttpURLConnection) new URL(u.toString()).openConnection();
                c.setConnectTimeout(10_000);
                c.setReadTimeout(60_000);
                c.setInstanceFollowRedirects(false);
                if (c.getResponseCode() != 200) throw new java.io.IOException("Status " + c.getResponseCode());
                String type = String.valueOf(c.getContentType()).split(";")[0].trim();
                String end = type.equals("application/pdf") ? ".pdf" : type.equals("image/jpeg") ? ".jpg" : type.equals("image/png") ? ".png" : null;
                if (end == null) throw new java.io.IOException("Typ " + type);
                File dir = Files.folder(this);
                dir.mkdirs();
                File f = new File(dir, "Dokument-" + u.toString().replaceAll("[^0-9]", "").replaceFirst("^.*8444", "") + "-" + System.currentTimeMillis() % 100000 + end);
                try (InputStream in = c.getInputStream(); OutputStream out = new FileOutputStream(f)) {
                    byte[] b = new byte[65536];
                    for (int n; (n = in.read(b)) > 0; ) out.write(b, 0, n);
                }
                Uri mine = new Uri.Builder().scheme("content").authority(FILES).appendPath(f.getName()).build();
                Intent i = new Intent(Intent.ACTION_VIEW).setDataAndType(mine, type).addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
                runOnUiThread(() -> { if (!isDestroyed()) show(i, "Keine App zum Anzeigen gefunden. Installiere zum Beispiel «Files by Google»."); });
            } catch (java.io.IOException e) {
                runOnUiThread(() -> { if (!isDestroyed()) toast("Das Dokument konnte nicht geladen werden."); });
            } finally {
                if (c != null) c.disconnect();
            }
        }).start();
    }

    private static void clear(File dir) {
        File[] all = dir.listFiles();
        if (all != null) for (File f : all) f.delete();
    }

    @Override protected void onActivityResult(int request, int result, Intent data) {
        super.onActivityResult(request, result, data);
        if (request != PICK || picked == null) return;
        List<Uri> got = new ArrayList<>();
        if (result == RESULT_OK && photo != null) got.add(photo);
        else if (result == RESULT_OK && data != null) {
            if (data.getClipData() != null) for (int n = 0; n < data.getClipData().getItemCount(); n++) got.add(data.getClipData().getItemAt(n).getUri());
            else if (data.getData() != null) got.add(data.getData());
        }
        picked.onReceiveValue(got.isEmpty() ? null : got.toArray(new Uri[0]));
        picked = null;
        photo = null;
    }

    private class Client extends WebViewClient {
        @Override public WebResourceResponse shouldInterceptRequest(WebView v, WebResourceRequest r) {
            String path = r.getUrl().getPath();
            if (!inside(r.getUrl()) || path == null) return null;
            return path.startsWith(INBOX) ? inboxAnswer(path) : path.startsWith(NOTICES) ? noticesAnswer(path) : null;
        }

        @Override public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest r) {
            Uri u = r.getUrl();
            if (inside(u) && !String.valueOf(u.getPath()).startsWith("/api/")) return false;
            if (r.isForMainFrame()) open(u);
            return true;
        }

        @Override public void onPageStarted(WebView v, String url, Bitmap icon) { failed = false; }

        @Override public void onPageFinished(WebView v, String url) {
            if (!failed) { problem.setVisibility(View.GONE); v.setVisibility(View.VISIBLE); }
        }

        @Override public void onReceivedError(WebView v, WebResourceRequest r, WebResourceError e) {
            if (r.isForMainFrame()) fail("Das Family Tool ist nicht erreichbar.\n\nIst Tailscale auf diesem Handy eingeschaltet?");
        }

        @Override public void onReceivedHttpError(WebView v, WebResourceRequest r, WebResourceResponse e) {
            if (!r.isForMainFrame()) return;
            fail(e.getStatusCode() == 403 ? "Dieses Tailscale-Konto ist für das Family Tool noch nicht freigegeben." : "Das Family Tool antwortet nicht richtig (Fehler " + e.getStatusCode() + ").");
        }

        @Override public boolean onRenderProcessGone(WebView v, android.webkit.RenderProcessGoneDetail d) { recreate(); return true; }
    }

    private boolean cameraAllowed() { return checkSelfPermission(Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED; }

    @Override public void onRequestPermissionsResult(int request, String[] names, int[] results) {
        super.onRequestPermissionsResult(request, names, results);
        if (request != CAMERA || wantsCamera == null) return;
        if (cameraAllowed()) wantsCamera.grant(new String[] {PermissionRequest.RESOURCE_VIDEO_CAPTURE}); else wantsCamera.deny();
        wantsCamera = null;
    }

    private class Chrome extends WebChromeClient {
        /** Kamera nur für das Family Tool selbst, nie das Mikrofon. */
        @Override public void onPermissionRequest(PermissionRequest r) {
            Uri o = r.getOrigin();
            boolean camera = java.util.Arrays.asList(r.getResources()).contains(PermissionRequest.RESOURCE_VIDEO_CAPTURE);
            if (!camera || !inside(o)) { r.deny(); return; }
            if (cameraAllowed()) { r.grant(new String[] {PermissionRequest.RESOURCE_VIDEO_CAPTURE}); return; }
            if (wantsCamera != null) wantsCamera.deny();
            wantsCamera = r;
            requestPermissions(new String[] {Manifest.permission.CAMERA}, CAMERA);
        }

        @Override public void onPermissionRequestCanceled(PermissionRequest r) { if (r == wantsCamera) wantsCamera = null; }

        /** Links mit target=_blank: Ziel in einer Hilfsansicht abfangen, dann richtig öffnen. */
        @Override public boolean onCreateWindow(WebView v, boolean dialog, boolean gesture, Message result) {
            if (!gesture) return false;
            WebView helper = new WebView(MainActivity.this);
            helper.setWebViewClient(new WebViewClient() {
                private boolean done;
                private void take(Uri u) {
                    if (done) return;
                    done = true;
                    open(u);
                    helper.post(helper::destroy);
                }
                @Override public boolean shouldOverrideUrlLoading(WebView w, WebResourceRequest r) { take(r.getUrl()); return true; }
                @Override public void onPageStarted(WebView w, String url, Bitmap icon) { if (!"about:blank".equals(url)) { w.stopLoading(); take(Uri.parse(url)); } }
            });
            ((WebView.WebViewTransport) result.obj).setWebView(helper);
            result.sendToTarget();
            return true;
        }

        @Override public boolean onShowFileChooser(WebView v, ValueCallback<Uri[]> cb, FileChooserParams p) {
            if (picked != null) picked.onReceiveValue(null);
            picked = cb;
            photo = null;
            try {
                // Wer die Kamera abgelehnt hat, darf auch die Kamera-App nicht starten (Regel von Android).
                if (p.isCaptureEnabled() && !cameraAllowed()) toast("Kamera nicht erlaubt. Freigeben unter Einstellungen → Apps → Family Tool.");
                if (p.isCaptureEnabled() && cameraAllowed()) {
                    Files.folder(MainActivity.this).mkdirs();
                    photo = new Uri.Builder().scheme("content").authority(FILES).appendPath("Foto-" + System.currentTimeMillis() + ".jpg").build();
                    Intent shoot = new Intent(MediaStore.ACTION_IMAGE_CAPTURE).putExtra(MediaStore.EXTRA_OUTPUT, photo).addFlags(Intent.FLAG_GRANT_WRITE_URI_PERMISSION | Intent.FLAG_GRANT_READ_URI_PERMISSION);
                    shoot.setClipData(ClipData.newRawUri("", photo));
                    startActivityForResult(shoot, PICK);
                    return true;
                }
                // Sonst alle Dateien zeigen: Endungen wie .etax.zip kennt Android nicht, geprüft wird auf dem Server.
                boolean pictures = p.getAcceptTypes().length > 0 && p.getAcceptTypes()[0].startsWith("image/");
                Intent choose = new Intent(Intent.ACTION_GET_CONTENT).addCategory(Intent.CATEGORY_OPENABLE).setType("*/*").putExtra(Intent.EXTRA_ALLOW_MULTIPLE, p.getMode() == FileChooserParams.MODE_OPEN_MULTIPLE);
                if (pictures) choose.putExtra(Intent.EXTRA_MIME_TYPES, new String[] {"image/*", "application/pdf"});
                startActivityForResult(choose, PICK);
                return true;
            } catch (ActivityNotFoundException e) {
                picked = null;
                photo = null;
                return false;
            }
        }
    }

    private void fail(String text) {
        failed = true;
        problemText.setText(text);
        problem.setVisibility(View.VISIBLE);
        web.setVisibility(View.INVISIBLE);
    }

    private View buildProblem() {
        int pad = Math.round(32 * getResources().getDisplayMetrics().density);
        problem = new LinearLayout(this);
        problem.setOrientation(LinearLayout.VERTICAL);
        problem.setGravity(Gravity.CENTER);
        problem.setPadding(pad, pad, pad, pad);
        problem.setBackgroundColor(Color.parseColor("#4c2fb0"));
        problem.setVisibility(View.GONE);
        TextView icon = new TextView(this);
        icon.setText("🏡");
        icon.setTextSize(56);
        icon.setGravity(Gravity.CENTER);
        problemText = new TextView(this);
        problemText.setTextColor(Color.WHITE);
        problemText.setTextSize(18);
        problemText.setGravity(Gravity.CENTER);
        problemText.setPadding(0, pad / 2, 0, pad);
        Button again = new Button(this);
        again.setText("Nochmals versuchen");
        again.setOnClickListener(x -> reload());
        Button vpn = new Button(this);
        vpn.setText("Tailscale öffnen");
        vpn.setOnClickListener(x -> {
            Intent i = getPackageManager().getLaunchIntentForPackage(TAILSCALE);
            if (i != null) start(i, "Tailscale lässt sich nicht öffnen"); else start(new Intent(Intent.ACTION_VIEW, Uri.parse("market://details?id=" + TAILSCALE)), "Tailscale ist nicht installiert");
        });
        for (View v : new View[] {icon, problemText, again, vpn}) problem.addView(v, new LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT));
        return problem;
    }
}

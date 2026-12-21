package ch.familytool.app;

import android.content.ContentProvider;
import android.content.ContentValues;
import android.database.Cursor;
import android.database.MatrixCursor;
import android.net.Uri;
import android.os.ParcelFileDescriptor;
import android.provider.OpenableColumns;
import java.io.File;
import java.io.FileNotFoundException;

/** Gibt ein geöffnetes Dokument an die PDF-App weiter und nimmt das Foto der Kamera-App entgegen. Nicht exportiert, Zugriff nur mit der pro Aufruf erteilten Erlaubnis. */
public class Files extends ContentProvider {
    static File folder(android.content.Context c) { return new File(c.getCacheDir(), "dokumente"); }

    /** Nur der Dateiname zählt, damit niemand mit «../» aus dem Ordner herauskommt. */
    private File file(Uri uri) {
        String name = uri.getLastPathSegment();
        return new File(folder(getContext()), new File(name == null ? "x" : name).getName());
    }

    @Override public boolean onCreate() { return true; }

    @Override public ParcelFileDescriptor openFile(Uri uri, String mode) throws FileNotFoundException {
        return ParcelFileDescriptor.open(file(uri), ParcelFileDescriptor.parseMode(mode));   // schreiben darf nur die Kamera, mit eigener Erlaubnis
    }

    @Override public String getType(Uri uri) {
        String n = file(uri).getName();
        return n.endsWith(".pdf") ? "application/pdf" : n.endsWith(".jpg") ? "image/jpeg" : n.endsWith(".png") ? "image/png" : "application/octet-stream";
    }

    @Override public Cursor query(Uri uri, String[] want, String where, String[] args, String order) {
        String[] cols = want != null ? want : new String[] {OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE};
        File f = file(uri);
        Object[] row = new Object[cols.length];
        for (int i = 0; i < cols.length; i++) row[i] = OpenableColumns.DISPLAY_NAME.equals(cols[i]) ? f.getName() : OpenableColumns.SIZE.equals(cols[i]) ? (Object) f.length() : null;
        MatrixCursor c = new MatrixCursor(cols);
        c.addRow(row);
        return c;
    }

    @Override public Uri insert(Uri uri, ContentValues v) { throw new UnsupportedOperationException(); }
    @Override public int update(Uri uri, ContentValues v, String w, String[] a) { throw new UnsupportedOperationException(); }
    @Override public int delete(Uri uri, String w, String[] a) { throw new UnsupportedOperationException(); }
}

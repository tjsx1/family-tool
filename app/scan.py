"""Fotos von Dokumenten wie eine Scan-App aufbereiten und als PDF in Paperless ablegen.

Blattkante finden, Perspektive entzerren, Schatten und Papiergrau entfernen, Kontrast anheben. Alles rechnet hier auf
dem Rechner, gespeichert wird nichts: die Seiten liegen bis zum Ablegen nur im Browser. Das ist die einzige Stelle, die
in Paperless schreibt, und sie legt nur neue Dokumente an."""
import re
from datetime import datetime
from typing import Literal

import cv2
import httpx
import numpy as np

from . import contracts, docs, tax

Mode = Literal["farbe", "grau", "sw", "original"]
MAX_PIXELS = 60_000_000
DETECT = 900          # lange Seite für die Kantensuche
LONG = 3508           # A4 mit 300 dpi
MIN_AREA = 0.12
AUTO_TAG = "paperless-gpt-auto"   # hängt am Dokument, bis es automatisch benannt ist

cv2.setNumThreads(4)


class ScanError(ValueError):
    pass


def decode(blob: bytes) -> np.ndarray:
    size = _jpeg_or_png_size(blob)
    if size is None:
        raise ScanError("Das Foto lässt sich nicht lesen (erwartet wird JPEG oder PNG)")
    if size[0] * size[1] > MAX_PIXELS:
        raise ScanError("Das Foto ist zu gross")
    try:
        img = cv2.imdecode(np.frombuffer(blob, np.uint8), cv2.IMREAD_COLOR)
    except cv2.error:
        img = None
    if img is None or min(img.shape[:2]) < 50:
        raise ScanError("Das Foto lässt sich nicht lesen")
    return img


def _jpeg_or_png_size(b: bytes) -> tuple[int, int] | None:
    """Breite und Höhe aus dem Dateikopf, bevor etwas entpackt wird."""
    if b[:8] == b"\x89PNG\r\n\x1a\n" and len(b) > 24:
        return int.from_bytes(b[16:20], "big"), int.from_bytes(b[20:24], "big")
    if b[:2] != b"\xff\xd8":
        return None
    i = 2
    while i + 9 < len(b):
        if b[i] != 0xFF:
            return None
        m = b[i + 1]
        if m == 0xFF:
            i += 1
        elif 0xC0 <= m <= 0xCF and m not in (0xC4, 0xC8, 0xCC):
            return int.from_bytes(b[i + 7:i + 9], "big"), int.from_bytes(b[i + 5:i + 7], "big")
        else:
            i += 2 + int.from_bytes(b[i + 2:i + 4], "big")
    return None


# ---------- Blattkante ----------

def order(pts) -> np.ndarray:
    """Oben links, oben rechts, unten rechts, unten links. Nach Winkel sortiert, das hält auch schräge Blätter aus."""
    pts = np.asarray(pts, np.float32).reshape(4, 2)
    c = pts.mean(axis=0)
    pts = pts[np.argsort(np.arctan2(pts[:, 1] - c[1], pts[:, 0] - c[0]))]
    return np.roll(pts, -int(pts.sum(axis=1).argmin()), axis=0)


def _masks(small):
    lab = cv2.cvtColor(small, cv2.COLOR_BGR2LAB)
    light = cv2.GaussianBlur(lab[:, :, 0], (5, 5), 0)
    # Papier ist heller und farbloser als Holz, Stoff oder Haut.
    chroma = cv2.magnitude(lab[:, :, 1].astype(np.float32) - 128, lab[:, :, 2].astype(np.float32) - 128)
    paper = cv2.GaussianBlur(np.clip(light.astype(np.float32) - 1.6 * chroma, 0, 255).astype(np.uint8), (5, 5), 0)
    close = lambda m, k: cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((k, k), np.uint8))
    for g in (paper, light):
        _, m = cv2.threshold(g, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        yield cv2.morphologyEx(close(m, 15), cv2.MORPH_OPEN, np.ones((9, 9), np.uint8))
    for g in (light, paper):
        for lo, hi in ((30, 90), (60, 160)):
            yield close(cv2.dilate(cv2.Canny(g, lo, hi), np.ones((3, 3), np.uint8)), 7)
    # Weisses Blatt auf hellem Tisch: Schrift wegfüllen und die Papierfläche von der Bildmitte aus füllen.
    h, w = small.shape[:2]
    f = 320 / max(h, w)
    tiny = close(cv2.resize(small, None, fx=f, fy=f, interpolation=cv2.INTER_AREA), 9)
    tiny = cv2.cvtColor(cv2.bilateralFilter(tiny, 7, 12, 5), cv2.COLOR_BGR2LAB)
    th, tw = tiny.shape[:2]
    for step in (1, 2):
        for y in (.5, .3, .7):
            m = np.zeros((th + 2, tw + 2), np.uint8)
            cv2.floodFill(tiny, m, (tw // 2, int(y * th)), 0, (step,) * 3, (step,) * 3, 4 | cv2.FLOODFILL_MASK_ONLY | (255 << 8))
            m = cv2.morphologyEx(close(m[1:-1, 1:-1], 9), cv2.MORPH_OPEN, np.ones((7, 7), np.uint8))
            yield cv2.threshold(cv2.resize(m, (w, h)), 127, 255, cv2.THRESH_BINARY)[1]


def _quad(contour) -> np.ndarray | None:
    hull = cv2.convexHull(contour)
    length = cv2.arcLength(hull, True)
    for eps in (0.015, 0.025, 0.04, 0.06):
        a = cv2.approxPolyDP(hull, eps * length, True)
        if len(a) == 4:
            return order(a)
        if len(a) < 4:
            break
    return order(cv2.boxPoints(cv2.minAreaRect(hull)))


def _edge(lab: np.ndarray, q: np.ndarray) -> float:
    """Schwächste Seite des Vierecks: Anteil der Strecke, auf der innen und aussen wirklich verschieden sind.

    Verglichen wird je der hellste Punkt eines schmalen Streifens, also Papier statt Schrift. Eine Tabelle mitten auf
    einem angeschnittenen Blatt fällt so durch: aussen ist dasselbe Papier wie innen."""
    h, w = lab.shape[:2]
    center, worst = q.mean(axis=0), 1.0
    reach = np.arange(4, 17, 2) * max(h, w) / DETECT
    for i in range(4):
        a, b = q[i], q[(i + 1) % 4]
        normal = np.array([-(b - a)[1], (b - a)[0]]) / (np.linalg.norm(b - a) + 1e-6)
        if normal @ (center - a) < 0:
            normal = -normal
        line = a + np.linspace(.04, .96, 60)[:, None] * (b - a)

        def paper(sign):
            p = (line[None] + sign * reach[:, None, None] * normal).round().astype(int)
            valid = ((p >= 0) & (p < [w, h])).all(axis=2)
            c = lab[np.clip(p[..., 1], 0, h - 1), np.clip(p[..., 0], 0, w - 1)].astype(np.float32)
            return c[np.where(valid, c[..., 0], -1).argmax(axis=0), np.arange(60)], valid[0]
        (inner, _), (outer, valid) = paper(1), paper(-1)
        diff = np.where(valid, np.linalg.norm(inner - outer, axis=1), 99)   # das Blatt reicht bis zum Bildrand
        worst = min(worst, float((diff > 6).mean()))
    return worst


def detect(img: np.ndarray) -> tuple[list[list[float]], bool]:
    """Ecken des Blatts als Anteile von Breite und Höhe. Ohne klare Kante das ganze Bild und False."""
    h, w = img.shape[:2]
    f = DETECT / max(h, w)
    small = cv2.resize(img, None, fx=f, fy=f, interpolation=cv2.INTER_AREA) if f < 1 else img
    sh, sw = small.shape[:2]
    lab = cv2.GaussianBlur(cv2.cvtColor(small, cv2.COLOR_BGR2LAB), (5, 5), 0)
    best, best_score = None, 0.0
    for mask in _masks(small):
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        for c in sorted(contours, key=cv2.contourArea, reverse=True)[:4]:
            hull = cv2.contourArea(cv2.convexHull(c))
            if hull < MIN_AREA * sh * sw:
                break
            q = _quad(c)
            inside = np.zeros((sh, sw), np.uint8)
            cv2.fillConvexPoly(inside, q.astype(np.int32), 255)
            area = cv2.countNonZero(inside)
            if not area or area > 0.985 * sh * sw:
                continue
            shape = np.zeros_like(inside)
            cv2.drawContours(shape, [cv2.convexHull(c)], -1, 255, -1)
            # Wie genau deckt sich die Form mit einem Viereck? Grösse hilft nur ein wenig.
            fit = cv2.countNonZero(inside & shape) / cv2.countNonZero(inside | shape)
            score = fit ** 4 * (area / (sh * sw)) ** 0.35
            # Ecken am Bildrand sind meist der Tisch, nicht das Blatt (z. B. kariertes Tischtuch).
            rim = int((((q < 0.012 * max(sh, sw)) | (q > np.array([sw, sh]) - 0.012 * max(sh, sw))).any(axis=1)).sum())
            score *= (1, .9, .7, 0, 0)[rim]
            if fit > 0.85 and score > best_score and (edge := _edge(lab, q)) > 0.7 and score * edge > best_score:
                best, best_score = q, score * edge
    if best is None:
        return [[0, 0], [1, 0], [1, 1], [0, 1]], False
    best = best + (best.mean(axis=0) - best) * 0.006   # eine Spur nach innen, sonst bleibt ein Strich vom Tisch
    return [[float(np.clip(x / sw, 0, 1)), float(np.clip(y / sh, 0, 1))] for x, y in best], True


def straighten(img: np.ndarray, corners) -> np.ndarray:
    h, w = img.shape[:2]
    q = np.array(corners, np.float32) * [w, h]
    q = q.astype(np.float32)
    if not cv2.isContourConvex(q) or cv2.contourArea(q) < 0.005 * w * h:
        raise ScanError("Die vier Ecken ergeben kein Blatt. Bitte neu setzen")
    side = lambda a, b: float(np.linalg.norm(q[a] - q[b]))
    ow, oh = max(side(0, 1), side(3, 2)), max(side(0, 3), side(1, 2))
    # Schräg fotografiertes A4 hat nie genau das richtige Verhältnis: nahe dran heisst A4.
    ratio = max(ow, oh) / min(ow, oh)
    if 1.30 < ratio < 1.54:
        ow, oh = (max(oh / 2 ** .5, ow), max(oh, ow * 2 ** .5)) if oh > ow else (max(ow, oh * 2 ** .5), max(ow / 2 ** .5, oh))
    f = min(1.0, (LONG if ratio < 2.2 else 2 * LONG) / max(ow, oh))
    ow, oh = max(40, round(ow * f)), max(40, round(oh * f))
    m = cv2.getPerspectiveTransform(q, np.array([[0, 0], [ow - 1, 0], [ow - 1, oh - 1], [0, oh - 1]], np.float32))
    return cv2.warpPerspective(img, m, (ow, oh), flags=cv2.INTER_CUBIC if f > .7 else cv2.INTER_AREA, borderMode=cv2.BORDER_REPLICATE)


# ---------- Bild verbessern ----------

def _flatten(img: np.ndarray) -> np.ndarray:
    """Beleuchtung herausrechnen: Papierfarbe je Stelle schätzen und durch sie teilen. Schatten und Gelbstich verschwinden."""
    h, w = img.shape[:2]
    f = min(1.0, 600 / max(h, w))
    small = cv2.resize(img, (max(1, round(w * f)), max(1, round(h * f))), interpolation=cv2.INTER_AREA)
    # Dunkle Schrift wegfüllen, dann glätten.
    k = max(9, round(min(small.shape[:2]) / 14) | 1)
    bg = cv2.morphologyEx(small, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)))
    bg = cv2.medianBlur(bg, k)
    bg = cv2.GaussianBlur(bg, (0, 0), k / 3)
    # Grosse dunkle Flächen (Bilder, Balken) sind kein Schatten und sollen dunkel bleiben.
    level = cv2.cvtColor(bg, cv2.COLOR_BGR2GRAY).astype(np.float32)
    paper = float(np.percentile(level, 85))
    tint = np.median(bg[level >= np.percentile(level, 60)], axis=0).astype(np.float32)
    keep = np.clip((level - 0.30 * paper) / (0.20 * paper + 1), 0, 1)[:, :, None]
    bg = bg.astype(np.float32) * keep + tint * (1 - keep)
    bg = cv2.resize(bg, (w, h), interpolation=cv2.INTER_LINEAR)
    return np.clip(img.astype(np.float32) / np.maximum(bg, 1) * 255, 0, 255).astype(np.uint8)


def _levels(img: np.ndarray) -> np.ndarray:
    """Papier wird weiss, Schrift dunkel."""
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    black = min(110.0, float(np.percentile(gray, 0.7)))
    white = float(np.clip(np.percentile(gray, 60) - 14, black + 60, 246))
    x = np.clip((np.arange(256, dtype=np.float32) - black) / (white - black), 0, 1)
    return cv2.LUT(img, (x ** 1.25 * 255).astype(np.uint8))


def enhance(img: np.ndarray, mode: Mode) -> np.ndarray:
    if mode == "original":
        return img
    out = _levels(cv2.bilateralFilter(_flatten(img), 5, 22, 5))
    soft = cv2.GaussianBlur(out, (0, 0), 1.6)
    out = cv2.addWeighted(out, 1.5, soft, -0.5, 0)
    if mode == "farbe":
        return out
    gray = cv2.cvtColor(out, cv2.COLOR_BGR2GRAY)
    if mode == "grau":
        return gray
    k = max(15, round(min(gray.shape) / 40) | 1)
    local = cv2.adaptiveThreshold(cv2.GaussianBlur(gray, (3, 3), 0), 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, k, 14)
    local[gray < 90] = 0   # satte Flächen bleiben gefüllt
    return local


def render(blob: bytes, corners, mode: Mode, turns: int) -> bytes:
    out = enhance(straighten(decode(blob), corners), mode)
    if turns % 4:
        out = cv2.rotate(out, (cv2.ROTATE_90_CLOCKWISE, cv2.ROTATE_180, cv2.ROTATE_90_COUNTERCLOCKWISE)[turns % 4 - 1])
    return cv2.imencode(".jpg", out, [cv2.IMWRITE_JPEG_QUALITY, 88, cv2.IMWRITE_JPEG_OPTIMIZE, 1])[1].tobytes()


# ---------- PDF und Paperless ----------

def pdf(pages: list[bytes]) -> bytes:
    """Ein JPEG pro Seite, unverändert eingebettet."""
    objects: list[bytes] = [b"<< /Type /Catalog /Pages 2 0 R >>", b""]
    kids = []
    for jpg in pages:
        size = _jpeg_or_png_size(jpg) if jpg[:2] == b"\xff\xd8" else None
        if not size or size[0] * size[1] > MAX_PIXELS:
            raise ScanError("Eine Seite ist kein gültiges Bild")
        img = cv2.imdecode(np.frombuffer(jpg, np.uint8), cv2.IMREAD_UNCHANGED | cv2.IMREAD_IGNORE_ORIENTATION)
        if img is None:
            raise ScanError("Eine Seite ist kein gültiges Bild")
        (h, w), color = img.shape[:2], img.ndim == 3
        if abs(max(w, h) / min(w, h) - 2 ** .5) < 0.02:
            pw, ph = (595.28, 841.89) if h > w else (841.89, 595.28)
        else:
            pw, ph = w * 72 / 300, h * 72 / 300
        n = len(objects)
        draw = f"q {pw:.2f} 0 0 {ph:.2f} 0 0 cm /I Do Q".encode()
        objects += [f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {pw:.2f} {ph:.2f}] /Resources << /XObject << /I {n + 2} 0 R >> >> /Contents {n + 3} 0 R >>".encode(),
                    f"<< /Type /XObject /Subtype /Image /Width {w} /Height {h} /ColorSpace /Device{'RGB' if color else 'Gray'} /BitsPerComponent 8 /Filter /DCTDecode /Length {len(jpg)} >>\nstream\n".encode() + jpg + b"\nendstream",
                    f"<< /Length {len(draw)} >>\nstream\n".encode() + draw + b"\nendstream"]
        kids.append(f"{n + 1} 0 R")
    objects[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>".encode()
    out, at = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n"), []
    for i, o in enumerate(objects, 1):
        at.append(len(out))
        out += f"{i} 0 obj\n".encode() + o + b"\nendobj\n"
    start = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode() + b"".join(f"{a:010} 00000 n \n".encode() for a in at)
    return bytes(out + f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{start}\n%%EOF\n".encode())


def store(data: bytes, name: str) -> str:
    """Legt ein neues Dokument an und liefert die Auftragsnummer. Titel, Tags und Datum setzt Paperless selbst."""
    try:
        with tax.connect() as h:
            r = h.post(f"{tax.URL}/api/documents/post_document/", files={"document": (name, data, "application/pdf")}, timeout=60)
            r.raise_for_status()
            return str(r.json())
    except (httpx.HTTPError, ValueError) as e:
        raise tax.PaperlessError(f"Paperless hat das Dokument nicht angenommen ({type(e).__name__}).") from e


def filename(now: datetime, given: str = "") -> str:
    """Ohne brauchbaren Namen «Scan vom …». Paperless macht daraus den vorläufigen Titel."""
    stem = " ".join(re.sub(r"[^\w .,()+&'-]", " ", re.sub(r"\.pdf$", "", given, flags=re.I)).split()).strip(". ")[:100]
    return f"{stem or f'Scan vom {now:%d.%m.%Y %H.%M.%S}'}.pdf"


def state(task: str) -> dict:
    """Wo steht der Auftrag? wartet → liest → benennt → fertig oder fehler."""
    data = contracts._get("tasks", task_id=task)
    rows = data["results"] if isinstance(data, dict) else data
    if not rows:
        return {"state": "wartet"}
    t = rows[0]
    status = str(t.get("status", "")).lower()
    if status in ("failure", "failed", "revoked"):
        why = str(t.get("result_data") or t.get("result") or t.get("result_message") or "")
        return {"state": "fehler", "text": "Dieses Dokument ist schon im Archiv." if "duplicate" in why.lower() else "Paperless konnte das Dokument nicht einlesen."}
    if status != "success":
        return {"state": "liest"}
    ids = t.get("related_document_ids") or [t.get("related_document")]
    if not ids or not ids[0]:
        return {"state": "fehler", "text": "Paperless hat das Dokument verworfen, vermutlich ist es schon im Archiv."}
    docs._cache["data"] = None   # die Liste soll es sofort zeigen
    doc = next((d for d in docs.overview()["docs"] if d["id"] == int(ids[0])), None)
    if not doc:
        return {"state": "liest"}
    auto = {t["id"] for t in contracts._get("tags", name__iexact=AUTO_TAG)["results"]}
    return {"state": "benennt" if auto & set(contracts._get(f"documents/{doc['id']}")["tags"]) else "fertig", "doc": doc}

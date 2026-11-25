#!/usr/bin/env python3
"""FH Coach — движок: определение трассы по следу координат и живые подсказки.

Официального источника «списка трасс» у Forza нет, поэтому трассу узнаём
по отпечатку: след (x, z) круга нормализуется и сравнивается с базой.
База хранится локально (tracks.json) и пополняется сама: новая трасса ->
программа предложит назвать её.

Отпечаток v2 (двойной, оба инвариантны к сдвигу/повороту/масштабу/точке старта):
  - points:    след, ресэмплированный в N_POINTS точек по длине пути,
               центрированный, отмасштабированный на длину пути и повёрнутый
               по главной оси (PCA) в канонический вид;
  - signature: последовательность углов поворота курса между соседними
               точками следа (не зависит от поворота вообще).
Совпадение считаем по комбинации двух метрик — так устойчивее к шуму GPS
и к почти-круговым трассам, где PCA-угол нестабилен.
База v1 (только "fingerprint" без signature) при загрузке мигрирует автоматически.
"""
import bisect
import hashlib
import json
import math
import os

DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tracks.json")
N_POINTS = 120          # точек в отпечатке
MATCH_THRESHOLD = 0.016  # комбинированная дистанция для совпадения
_SIG_WEIGHT = 0.15       # вес угловой метрики в комбинированной дистанции
_MIN_PATH_M = 300.0      # след короче — не трасса, а двор/пит-лейн


def _trace(lap_frames):
    return [(f["pos"][0], f["pos"][2]) for f in lap_frames if f.get("pos")]


def _resample(pts):
    """Равномерный ресэмплинг пути в N_POINTS точек с линейной интерполяцией."""
    if len(pts) < 2:
        return [], 0.0
    seg = [math.hypot(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1])
           for i in range(len(pts) - 1)]
    total = sum(seg)
    if total <= 0:
        return [], 0.0
    step = total / (N_POINTS - 1)
    out, acc = [pts[0]], 0.0
    for i, s in enumerate(seg):
        while acc + s >= step * len(out) and len(out) < N_POINTS:
            t = (step * len(out) - acc) / s if s > 0 else 0.0
            out.append((pts[i][0] + t * (pts[i + 1][0] - pts[i][0]),
                        pts[i][1] + t * (pts[i + 1][1] - pts[i][1])))
        acc += s
    while len(out) < N_POINTS:
        out.append(pts[-1])
    return out, total


def _pca_canonical(pts):
    """Центрируем, поворачиваем на главную ось (PCA), масштаб = длина пути."""
    rs, total = _resample(pts)
    if not rs:
        return []
    n = len(rs)
    cx = sum(p[0] for p in rs) / n
    cy = sum(p[1] for p in rs) / n
    cen = [(p[0] - cx, p[1] - cy) for p in rs]
    sxx = sum(x * x for x, _ in cen)
    syy = sum(y * y for _, y in cen)
    sxy = sum(x * y for x, y in cen)
    th = 0.5 * math.atan2(2 * sxy, sxx - syy)
    c, s = math.cos(-th), math.sin(-th)
    return [((x * c - y * s) / total, (x * s + y * c) / total) for x, y in cen]


def _turn_signature(pts):
    """Углы поворота курса (со сглаживанием) — инвариантны к повороту следа."""
    rs, total = _resample(pts)
    if not rs:
        return []
    hd = [math.atan2(rs[i + 1][1] - rs[i][1], rs[i + 1][0] - rs[i][0])
          for i in range(len(rs) - 1)]
    sm, w = [], 2
    for i in range(len(hd)):
        lo, hi = max(0, i - w), min(len(hd), i + w + 1)
        sx = sum(math.cos(hd[j]) for j in range(lo, hi))
        sy = sum(math.sin(hd[j]) for j in range(lo, hi))
        sm.append(math.atan2(sy, sx))
    sig = []
    for i in range(len(sm) - 1):
        d = sm[i + 1] - sm[i]
        while d > math.pi:
            d -= 2 * math.pi
        while d < -math.pi:
            d += 2 * math.pi
        sig.append(round(d, 5))
    return sig


def fingerprint(lap_frames) -> list[tuple[float, float]]:
    """Канонический след (N_POINTS точек, PCA-кадр). Пустой список — след плохой."""
    pts = _trace(lap_frames)
    return _pca_canonical(pts)


def signature(lap_frames) -> list[float]:
    """Угловой отпечаток следа."""
    return _turn_signature(_trace(lap_frames))


def path_length(lap_frames) -> float:
    pts = _trace(lap_frames)
    return sum(math.hypot(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1])
               for i in range(len(pts) - 1)) if len(pts) > 1 else 0.0


def _pdist(fp1, fp2) -> float:
    """Среднее расстояние между каноническими следами: 4 варианта зеркала PCA
    x циклические сдвиги (инвариант к точке старта)."""
    n = len(fp1)
    best = 1e9
    variants = (fp2,
                [(-x, y) for x, y in fp2],
                [(x, -y) for x, y in fp2],
                [(-x, -y) for x, y in fp2])
    for v in variants:
        for shift in range(0, n, 2):
            d = sum(math.hypot(fp1[(i + shift) % n][0] - v[i][0],
                               fp1[(i + shift) % n][1] - v[i][1])
                    for i in range(n)) / n
            if d < best:
                best = d
    return best


def _sdist(s1, s2) -> float:
    """Средняя циклическая разница углов (инвариант к точке старта)."""
    if not s1 or not s2:
        return 1e9
    n = min(len(s1), len(s2))
    best = 1e9
    for shift in range(len(s1)):
        d = 0.0
        for i in range(n):
            dd = abs(s1[(i + shift) % len(s1)] - s2[i])
            d += min(dd, 2 * math.pi - dd)
        d /= n
        if d < best:
            best = d
    return best


def _match_dist(fp, sig, entry) -> float:
    """Комбинированная дистанция до записи базы (меньше = похоже)."""
    d = _pdist(fp, [tuple(p) for p in entry["fingerprint"]])
    s = entry.get("signature")
    if s and sig:
        d += _SIG_WEIGHT * _sdist(sig, s)
    return d


class TrackDB:
    def __init__(self, path: str = DB_PATH):
        self.path = path
        self.tracks = {}
        if os.path.exists(path):
            with open(path) as f:
                self.tracks = json.load(f)
            self._migrate()

    def _migrate(self):
        """Записи v1 (без signature): достраиваем signature и PCA-кадр."""
        changed = False
        for data in self.tracks.values():
            if "signature" not in data and data.get("fingerprint"):
                pts = [tuple(p) for p in data["fingerprint"]]
                data["signature"] = _turn_signature(pts)
                data["fingerprint"] = _pca_canonical(pts) or data["fingerprint"]
                changed = True
        if changed:
            self.save()

    def save(self):
        with open(self.path, "w") as f:
            json.dump(self.tracks, f, ensure_ascii=False, indent=1)

    def _match_lap(self, lap_frames):
        """Лучшее совпадение для одного круга: (имя|None, дистанция)."""
        fp = fingerprint(lap_frames)
        if not fp:
            return None, 1e9
        sig = _turn_signature(_trace(lap_frames))
        best, best_d = None, 1e9
        for name, data in self.tracks.items():
            if not data.get("fingerprint"):
                continue
            d = _match_dist(fp, sig, data)
            if d < best_d:
                best, best_d = name, d
        return best, best_d

    def identify(self, lap_frames) -> tuple[str | None, float]:
        """Возвращает (имя трассы или None, уверенность 0..1)."""
        best, best_d = self._match_lap(lap_frames)
        if best is not None and best_d < MATCH_THRESHOLD:
            conf = max(0.0, 1.0 - best_d / MATCH_THRESHOLD)
            return best, round(conf, 2)
        return None, 0.0

    def identify_any(self, laps_frames) -> tuple[str | None, float]:
        """Пробуем все круги (первый может быть неполным) — берём лучший матч."""
        best_name, best_conf, best_d = None, 0.0, 1e9
        for lf in laps_frames:
            if path_length(lf) < _MIN_PATH_M:
                continue
            name, d = self._match_lap(lf)
            if d < best_d:
                best_name, best_d = name, d
        if best_name is not None and best_d < MATCH_THRESHOLD:
            best_conf = max(0.0, 1.0 - best_d / MATCH_THRESHOLD)
            return best_name, round(best_conf, 2)
        return None, 0.0

    def nearest(self, lap_frames) -> tuple[str | None, float]:
        """Ближайшая трасса и дистанция — для диагностики промахов."""
        return self._match_lap(lap_frames)

    def add(self, name: str, lap_frames, reference_lap=None):
        fp = fingerprint(lap_frames)
        if not fp:
            raise ValueError("слишком короткий след для отпечатка")
        if path_length(lap_frames) < _MIN_PATH_M:
            raise ValueError(f"след короче {_MIN_PATH_M:.0f} м — это не трасса")
        self.tracks[name] = {
            "fingerprint": fp,
            "signature": _turn_signature(_trace(lap_frames)),
            "reference_lap": reference_lap or [],  # [[dist, speed_ms], ...]
        }
        self.save()


# ---------------- Живые подсказки (движок для overlay) ----------------

class HintEngine:
    """Сравнивает текущий заезд с референсным кругом и выдаёт подсказки.

    Референс — список (dist, speed_ms) лучшего круга. Подсказки:
      - 'brake': приближаемся к точке, где референс тормозил, а мы ещё нет;
      - 'full_throttle': референс уже в полном газе, а мы ещё нет;
      - 'too_fast': едем заметно быстрее референса на этом участке (риск);
      - 'apex_delta': после прохождения апекса — отставание/преимущество.
    """

    def __init__(self, reference: list[list[float]], brake_lookahead=45.0):
        self.ref = sorted(reference, key=lambda p: p[0])
        self.lookahead = brake_lookahead
        self._ref_dists = [p[0] for p in self.ref]
        self._ref_brake_zones = self._find_brake_zones()

    def _find_brake_zones(self) -> list[float]:
        zones = []
        for i in range(1, len(self.ref)):
            if self.ref[i][1] < self.ref[i - 1][1] - 4:
                zones.append(self.ref[i][0])
        return zones

    def _ref_speed(self, d: float) -> float:
        """Скорость референса на дистанции d (бинарный поиск, O(log n))."""
        if not self.ref:
            return 0.0
        i = bisect.bisect_left(self._ref_dists, d)
        if i <= 0:
            return self.ref[0][1]
        if i >= len(self.ref):
            return self.ref[-1][1]
        a, b = self.ref[i - 1], self.ref[i]
        return a[1] if abs(a[0] - d) <= abs(b[0] - d) else b[1]

    def hint(self, dist: float, speed_ms: float, braking: bool,
             throttle: float, lap_dist: float) -> str | None:
        if not self.ref:
            return None
        v_kmh = speed_ms * 3.6
        r_kmh = self._ref_speed(dist) * 3.6
        for zb in self._ref_brake_zones:
            ahead = (zb - dist) % lap_dist
            if 0 < ahead < self.lookahead and not braking and v_kmh > r_kmh - 5:
                return f"ТОРМОЗИ через {int(ahead)} м"
        if not braking and throttle < 0.6 and v_kmh < r_kmh - 8:
            return "ГАЗ!"
        if v_kmh > r_kmh + 18:
            return "МНОГО! Сбрось скорость"
        return None

    def corner_report(self, corners_ref, corners_now) -> str:
        """Сравнение скоростей в апексах после круга."""
        if not corners_ref:
            return ""
        deltas = []
        for cr, cn in zip(corners_ref, corners_now):
            if cr.min_speed_kmh > 0 and cn.min_speed_kmh > 0:
                deltas.append(cn.min_speed_kmh - cr.min_speed_kmh)
        if not deltas:
            return ""
        worst = min(deltas)
        if worst < -5:
            return f"Самый медленный апекс: {-worst:.0f} км/ч ниже референса — там главный запас времени"
        return "Скорости в апексах на уровне референса"

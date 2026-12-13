# TODO(kontrol): Modül açıklamasında 'n < 8 z-score, n >= 8 Holt-Winters' yazıyor; kod ise <5 z-score, 5-13 EWMA, >=14 Holt-Winters kullanıyor. Hangisinin doğru olduğu kontrol edilmeli.
"""
AnomalyDetector — MetricStore'daki geçmiş verilere bakarak mevcut değerin
anormal olup olmadığını saptar.

Yöntem seçimi (otomatik):
  - n < 8   → basit z-score (ortalama ± k·std)
  - n >= 8  → statsmodels Holt-Winters ExponentialSmoothing (trend + mevsimsel)

Her iki yöntem de aynı AnomalyResult arayüzünü döndürür.

Kurulum:
    pip install statsmodels
"""

from __future__ import annotations
from dataclasses import dataclass
from typing import Literal

import logging
import statistics

logger = logging.getLogger(__name__)


@dataclass
class AnomalyResult:
    """
    Tek bir metrik için anomali sonucu.
    `is_anomaly` True ise değer normal aralığın dışındadır. `lower_bound`/`upper_bound` beklenen aralığın sınırlarıdır; `method` hangi yöntemin kullanıldığını söyler.
    """
    metric_name:  str
    current:      float | None
    is_anomaly:   bool
    score:        float          # ne kadar sapkın (z-score veya normalize hata)
    method:       str            # "zscore" | "holt_winters"
    lower_bound:  float | None = None
    upper_bound:  float | None = None
    trend_direction: str = "stable"  # "up", "stable", "down"
    message:      str = ""

    @property
    def status(self) -> str:
        """Sonucu metin olarak verir: anomali varsa "ANOMALY", yoksa "OK"."""
        return "ANOMALY" if self.is_anomaly else "OK"


    def to_check_dict(self) -> dict:
        """run_results tablosuna yazilabilecek dict dondurur."""
        lo = self.lower_bound
        hi = self.upper_bound
        expected_str = (
            f"{lo} - {hi}" if lo is not None and hi is not None else "-"
        )
        return {
            "name":     self.metric_name,
            "passed":   not self.is_anomaly,
            "value":    self.current,
            "expected": expected_str,
            "message":  f"[{self.method}] trend={self.trend_direction} skor={self.score} {self.message}",
        }

# ── Yardımcı: geçmiş değerleri listele ───────────────────────────────────────

def _values(history: list[dict]) -> list[float]:
    """Geçmiş kayıt listesinden (`{run_at, value}` sözlükleri) yalnız sayısal değerleri çıkarır; None değerler atlanır."""
    # PostgreSQL NUMERIC sütunları Decimal döndürür; istatistik ve float işlemleri için float'a çevrilir.
    return [float(h["value"]) for h in history if h["value"] is not None]



# ── Yardımcı: Trend yönü belirle ────────────────────────────────────────────

def _detect_trend(hist: list[float]) -> str:
    """
    Son N değerin eğilimini belirle: artan/sabit/azalan
    En az 4 değer lazım (2+2 karşılaştırma için)
    """
    if len(hist) < 4:
        return "stable"
    
    # Son 3 değer vs. ondan önceki 3 değer
    mid = len(hist) // 2
    if mid < 2:
        mid = 2
    
    recent_avg  = sum(hist[-mid:]) / mid
    earlier_avg = sum(hist[:mid]) / mid
    
    # %5 tolerans
    pct_change = (recent_avg - earlier_avg) / (earlier_avg or 1e-9)
    
    if pct_change > 0.05:
        return "up"
    elif pct_change < -0.05:
        return "down"
    else:
        return "stable"

# ── Yöntem 1: Z-score (az veri için) ─────────────────────────────────────────

def _zscore_detect(name: str, current: float, hist: list[float],
                   threshold: float) -> AnomalyResult:
    """
    Basit z-skor yöntemi (az veri için). Ortalama ve standart sapma ile değerin kaç sigma uzakta olduğuna bakar.
    Geçmiş 2'den azsa anomali yok (False) kabul edilir. Standart sapma 0 ise 1e-9 kullanılır (sıfıra bölme olmasın).
    """
    if len(hist) < 2:
        return AnomalyResult(name, current, False, 0.0, "zscore",
                             message="Yeterli geçmiş veri yok (< 2)")

    mean = statistics.mean(hist)
    std  = statistics.stdev(hist) or 1e-9   # sıfıra bölmeyi önle

    z     = abs(current - mean) / std
    lower = mean - threshold * std
    upper = mean + threshold * std

    return AnomalyResult(
        metric_name  = name,
        current      = current,
        is_anomaly   = z > threshold,
        score        = round(z, 4),
        method       = "zscore",
        lower_bound  = round(lower, 4),
        upper_bound  = round(upper, 4),
        message      = f"z={z:.2f}, eşik={threshold}",
    trend_direction = _detect_trend(hist),
    )



def _ewma_detect(name: str, current: float, hist: list[float],
                 threshold: float, alpha: float = 0.3) -> AnomalyResult:
    """
    EWMA (Exponentially Weighted Moving Average) anomali tespiti.
    5-13 veri noktası için idealdir — trend'e duyarlı, hafif.
    alpha: düzleştirme faktörü (0<alpha<1, küçük=uzun hafıza)
    """
    if len(hist) < 2:
        return AnomalyResult(name, current, False, 0.0, "ewma",
                             message="Yeterli geçmiş veri yok (< 2)")
    # EWMA hesapla
    ewma = hist[0]
    sq_errors = []
    for val in hist[1:]:
        ewma = alpha * val + (1 - alpha) * ewma
        sq_errors.append((val - ewma) ** 2)
    # EWMA std (eksponansiyel ağırlıklı)
    ewma_std = (sum(sq_errors) / len(sq_errors)) ** 0.5 or 1e-9
    forecast = ewma
    error = abs(current - forecast)
    norm_score = error / ewma_std
    lower = forecast - threshold * ewma_std
    upper = forecast + threshold * ewma_std
    return AnomalyResult(
        metric_name  = name,
        current      = current,
        is_anomaly   = norm_score > threshold,
        score        = round(norm_score, 4),
        method       = "ewma",
        lower_bound  = round(lower, 4),
        upper_bound  = round(upper, 4),
        message      = f"tahmin={forecast:.2f}, hata={error:.2f}, alpha={alpha}",
    trend_direction = _detect_trend(hist),
    )

# ── Yöntem 2: Holt-Winters (yeterli veri için) ───────────────────────────────

def _holt_winters_detect(name: str, current: float, hist: list[float],
                         threshold: float) -> AnomalyResult:
    """
    Holt-Winters (üstel düzleştirme, trend + mevsimsel) ile bir sonraki değeri tahmin eder ve gerçek değerle farkına bakar. Çok veri gerektirir.
    statsmodels kurulu değilse veya model hata verirse z-skor yöntemine geri döner (model hatası log'a uyarı olarak yazılır).
    """
    try:
        from statsmodels.tsa.holtwinters import ExponentialSmoothing
        import numpy as np

        series = np.array(hist, dtype=float)

        # Mevsimsel dönem: 7 (haftalık) veya trend only
        seasonal_periods = 7 if len(series) >= 14 else None
        trend_type: Literal["add"] | None = "add"
        seasonal_type = "add" if seasonal_periods else None

        model = ExponentialSmoothing(
            series,
            trend=trend_type,
            seasonal=seasonal_type,
            seasonal_periods=seasonal_periods,
            initialization_method="estimated",
        ).fit(optimized=True)

        # Bir adım ilerisi tahmin
        forecast = float(model.forecast(1)[0])
        residuals = model.resid
        std = float(np.std(residuals)) or 1e-9

        error      = abs(current - forecast)
        norm_score = error / std
        lower      = forecast - threshold * std
        upper      = forecast + threshold * std

        return AnomalyResult(
            metric_name  = name,
            current      = current,
            is_anomaly   = norm_score > threshold,
            score        = round(norm_score, 4),
            method       = "holt_winters",
            lower_bound  = round(lower, 4),
            upper_bound  = round(upper, 4),
            message      = f"tahmin={forecast:.2f}, hata={error:.2f}, eşik={threshold}",
        trend_direction = _detect_trend(hist),
    )

    except ImportError:
        # statsmodels yoksa z-score'a geri dön
        return _zscore_detect(name, current, hist, threshold)

    except Exception as exc:
        # Model hatası sessizce yutulmaz: uyarı log'a yazılır ve z-skor ile devam edilir.
        logger.warning("Holt-Winters model hatası (%s), z-score'a dönülüyor: %s", name, exc)
        return _zscore_detect(name, current, hist, threshold)


# ── Ana sınıf ─────────────────────────────────────────────────────────────────

class AnomalyDetector:
    """
    MetricStore geçmişini kullanarak mevcut değerin anormal olup olmadığını saptar.

    Args:
        store:     MetricStore nesnesi
        threshold: Kaç standart sapma üstü anormal sayılsın (varsayılan: 3.0)
        history_days: Kaç günlük geçmiş kullanılsın
    """

    def __init__(self, store, threshold: float = 3.0, history_days: int = 30):
        """Dedektörü bir MetricStore ile oluşturur. `threshold` kaç standart sapmadan sonra anormal sayılacağını (varsayılan 3.0), `history_days` kaç günlük geçmişin kullanılacağını belirler."""
        self.store        = store
        self.threshold    = threshold
        self.history_days = history_days

    def detect(self, metric_name: str, current_value: float) -> AnomalyResult:
        """Tek metrik için anomali tespiti yap."""
        history  = self.store.history(metric_name, days=self.history_days)
        hist_vals = _values(history)

        if current_value is None:
            return AnomalyResult(metric_name, None, False, 0.0, "none",
                                 message="Mevcut değer None")

        # Kaynak sorgu (ör. custom_sql) Decimal döndürebilir; geçmiş değerlerle karışmaması için float'a çevrilir.
        current_value = float(current_value)

        # Yöntem seçimi: veri miktarına göre otomatik
        # < 5  → zscore  (basit, az veri)
        # 5-13 → ewma    (trend duyarlı, orta veri)
        # >=14 → holt_winters (mevsimsel, çok veri)
        n = len(hist_vals)
        if n >= 14:
            return _holt_winters_detect(metric_name, current_value,
                                        hist_vals, self.threshold)
        elif n >= 5:
            return _ewma_detect(metric_name, current_value,
                                hist_vals, self.threshold)
        else:
            return _zscore_detect(metric_name, current_value,
                                  hist_vals, self.threshold)

    def detect_all(self, results) -> list[AnomalyResult]:
        """
        CheckResult / herhangi bir 'name + value' listesi için toplu tespit.
        Önce mevcut değerleri kaydeder, sonra her birini analiz eder.
        """
        # DİKKAT: Değerler önce kaydedilir, sonra analiz edilir. Bu yüzden her değer kendi geçmişinin parçası olur ve sapma olduğundan az görünebilir.
        self.store.record_results(results)
        return [
            self.detect(r.name, r.value)
            for r in results
            if r.value is not None
        ]

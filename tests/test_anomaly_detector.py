# Bu dosya: dq/anomaly.py AnomalyDetector testleri. PostgreSQL kaynaklı Decimal değerlerin
# float geçmişle karışmasından kaynaklanan "unsupported operand type(s) for -" hatasını yakalar.
# Geçmiş değerler sahte store'dan gelir; veritabanı gerekmez.
from decimal import Decimal
from unittest.mock import MagicMock

import pytest

from dq.anomaly import AnomalyDetector


def make_store(float_values):
    """Verilen değerleri `history()` çıktısı biçiminde ({run_at, value}) döndüren sahte store üretir."""
    store = MagicMock()
    store.history.return_value = [
        {"run_at": f"2026-12-{i + 1:02d}", "value": v} for i, v in enumerate(float_values)
    ]
    return store


def history_values(n):
    """Hafif değişen n adet float geçmiş değer (std != 0)."""
    return [100.0 + (i % 5) * 0.1 for i in range(n)]


class TestAnomalyDetectorDecimal:
    """Kaynak sorgudan Decimal gelen mevcut değerle, float geçmişin birlikte kullanılması."""

    # holt_winters'ta hata yakalanıp "Model hatası" mesajıyla sessizce anomali yok dönüldüğü için mesaj da kontrol edilir.
    @pytest.mark.parametrize("n, yontem", [(3, "zscore"), (7, "ewma"), (20, "holt_winters")])
    def test_decimal_current_value_does_not_raise(self, n, yontem):
        """Decimal mevcut değer her yöntem yolunda hata vermeden, beklenen yöntemle sonuç döndürmeli."""
        store = make_store(history_values(n))
        detector = AnomalyDetector(store, threshold=3.0)
        result = detector.detect("tazelik", Decimal("100.2"))
        assert result.method == yontem
        assert "Model hatası" not in result.message
        assert isinstance(result.score, float)

    @pytest.mark.parametrize("n, yontem", [(3, "zscore"), (7, "ewma"), (20, "holt_winters")])
    def test_decimal_history_values_do_not_raise(self, n, yontem):
        """Geçmiş değerler Decimal (PostgreSQL NUMERIC) gelse de hata vermemeli."""
        store = make_store([Decimal(str(v)) for v in history_values(n)])
        detector = AnomalyDetector(store, threshold=3.0)
        result = detector.detect("tazelik", 100.2)
        assert result.method == yontem
        assert "Model hatası" not in result.message

    def test_decimal_current_value_still_detects_anomaly(self):
        """Decimal'e çevirme anomali mantığını bozmamalı: geçmişten çok uzak Decimal değer anomali sayılmalı."""
        store = make_store([100.0, 100.1, 100.2])
        detector = AnomalyDetector(store, threshold=3.0)
        result = detector.detect("tazelik", Decimal("9999"))
        assert result.is_anomaly is True
        assert result.method == "zscore"

    def test_detect_all_accepts_decimal_results(self):
        """detect_all, değeri Decimal olan CheckResult benzeri nesnelerle çalışmalı."""
        store = make_store(history_values(7))
        detector = AnomalyDetector(store, threshold=3.0)
        fake_result = MagicMock(name="tazelik", value=Decimal("100.3"))
        fake_result.name = "tazelik"
        results = detector.detect_all([fake_result])
        assert len(results) == 1
        assert results[0].metric_name == "tazelik"


class TestHoltWintersModelHatasi:
    """Holt-Winters model hatası: sessizce yutulmamalı; uyarı loglanmalı ve z-skor ile devam edilmeli."""

    def test_model_hatasi_loglanir_ve_zscore_a_doner(self, monkeypatch, caplog):
        """ExponentialSmoothing hata verirse: method 'zscore' olmalı, uyarı log'a yazılmalı, büyük sapma yine anomali sayılmalı."""
        import logging
        import statsmodels.tsa.holtwinters as hw

        def patlayan(*args, **kwargs):
            raise RuntimeError("yapay model hatası")

        monkeypatch.setattr(hw, "ExponentialSmoothing", patlayan)
        gecmis = history_values(20)

        with caplog.at_level(logging.WARNING, logger="dq.anomaly"):
            from dq.anomaly import _holt_winters_detect
            sonuc = _holt_winters_detect("siparis", 9999.0, gecmis, 3.0)

        assert sonuc.method == "zscore"
        assert sonuc.is_anomaly is True
        assert "Model hatası" not in sonuc.message
        assert any("Holt-Winters model hatası" in r.message and "yapay model hatası" in r.message
                   for r in caplog.records)

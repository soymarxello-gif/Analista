from __future__ import annotations

from tools.render_report import render


def test_render_includes_signal_rows_and_escapes_values():
    payload = {
        "run_id": "run-1",
        "status": "COMPLETED",
        "started_at": "2026-12-23T14:20:00+00:00",
        "universe_count": 2,
        "discovery_count": 1,
        "signal_count": 1,
        "visible_signal_count": 1,
        "ingestion": {"status": "COMPLETE", "source": "MARKET_DATA_ENGINE"},
        "funnel": {"eligible": 2},
        "signals": [
            {
                "symbol": "TEST",
                "state": "DATA_BLOCKED",
                "setup_type": "BREAKOUT",
                "setup_quality": 72.5,
                "data_confidence": 0.0,
                "trigger_price": 105.0,
                "stop_price": 99.0,
                "target_price": 117.0,
                "reasons": ["required_data_not_execution_grade", "<script>alert(1)</script>"],
                "metadata": {
                    "feed": "MDE",
                    "rsi14": 55.1,
                    "relative_volume20": 1.2,
                    "sector": "Technology",
                },
            }
        ],
        "errors": [],
    }

    document = render(payload)

    assert "TEST" in document
    assert "DATA_BLOCKED" in document
    assert "MARKET_DATA_ENGINE" in document
    assert "required_data_not_execution_grade" in document
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in document
    assert "<script>alert(1)</script>" not in document
    assert "visible_signal_count" in document
    # regresión: ninguna fila queda fuera de una tabla
    assert "</table>\n<tr>" not in document

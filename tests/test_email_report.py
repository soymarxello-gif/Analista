from __future__ import annotations

from tools.email_report import compose


def test_compose_summarizes_signals_and_escapes_html():
    payload = {
        "run_id": "run-1",
        "status": "COMPLETED",
        "started_at": "2026-12-23T14:20:00+00:00",
        "universe_count": 120,
        "discovery_count": 45,
        "signal_count": 2,
        "ingestion": {"status": "COMPLETE", "source": "MARKET_DATA_ENGINE"},
        "funnel": {"eligible": 120},
        "signals": [
            {
                "symbol": "AAA",
                "state": "READY_FOR_NEXT_SESSION",
                "setup_type": "BREAKOUT",
                "setup_quality": 82.0,
                "trigger_price": 105.0,
                "stop_price": 99.0,
                "target_price": 117.0,
                "reasons": ["market_closed_setup_preserved"],
                "metadata": {"sector": "Technology", "rsi14": 55.0},
            },
            {
                "symbol": "<b>BAD</b>",
                "state": "DATA_BLOCKED",
                "setup_type": "PULLBACK",
                "setup_quality": 70.0,
                "trigger_price": 10.0,
                "stop_price": 9.0,
                "target_price": 12.0,
                "reasons": ["required_data_not_execution_grade"],
                "metadata": {"sector": "Energy", "rsi14": 40.0},
            },
        ],
        "errors": [],
    }

    subject, text, html_body = compose(payload, "https://example.com/run/1")

    assert "2026-12-23" in subject
    assert "AAA" in text
    assert "READY_FOR_NEXT_SESSION" in text
    assert "https://example.com/run/1" in text
    assert "&lt;b&gt;BAD&lt;/b&gt;" in html_body
    # regresión: no debe quedar "totalesIngesta" pegado
    assert "totalesIngesta" not in text
    assert "Señales: 2 visibles de 2 totales" in text


def test_compose_distinguishes_visible_and_total_signals():
    payload = {
        "status": "COMPLETED",
        "started_at": "2026-12-23T14:20:00+00:00",
        "universe_count": 120,
        "discovery_count": 45,
        "signal_count": 30,
        "visible_signal_count": 20,
        "signals": [],
        "ingestion": {"status": "COMPLETE", "source": "MARKET_DATA_ENGINE"},
    }

    _, text, html_body = compose(payload)

    assert "20 visibles de 30 totales" in text
    assert "20 visibles de 30" in html_body

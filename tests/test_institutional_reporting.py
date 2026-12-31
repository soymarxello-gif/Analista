from institutional.reporting import assess_report


def _payload(**overrides):
    payload = {
        "status": "COMPLETED",
        "ingestion": {"status": "COMPLETE", "source": "MARKET_DATA_ENGINE"},
        "signals": [{"state": "READY_FOR_NEXT_SESSION"}],
        "errors": [],
        "market_regime": {"status": "RISK_OFF", "reasons": []},
    }
    payload.update(overrides)
    return payload


def test_report_warns_when_mde_publication_is_not_used():
    payload = _payload(ingestion={"status": "COMPLETE"})
    assert assess_report(payload)["status"] == "WARN"
    assert "market_data_engine_not_used" in assess_report(payload)["warnings"]


def test_report_warns_when_candidate_refresh_failed():
    payload = _payload(ingestion={"status": "COMPLETE", "source": "MARKET_DATA_ENGINE",
                                  "candidate_refresh": {"status": "PARTIAL", "errors": ["ALPACA_BARS_REFRESH:AAA..:x"]}})
    assert assess_report(payload)["status"] == "WARN"
    assert "candidate_refresh_failed" in assess_report(payload)["warnings"]


def test_report_warns_when_vix_is_unavailable():
    payload = _payload(market_regime={"status": "RISK_OFF", "reasons": ["vix_unavailable"]})
    assert assess_report(payload)["status"] == "WARN"
    assert "vix_unavailable" in assess_report(payload)["warnings"]


def test_report_fail_on_data_blocked():
    report = assess_report({"status": "DATA_BLOCKED_EMPTY_UNIVERSE", "signals": []})
    assert report["status"] == "FAIL"
    assert report["failure_stage"] == "universe"


def test_report_warn_when_signals_are_data_blocked():
    payload = {
        "status": "COMPLETED",
        "ingestion": {"status": "COMPLETE"},
        "errors": [],
        "market_regime": {"status": "RISK_ON"},
        "signals": [{"state": "DATA_BLOCKED"}],
    }
    report = assess_report(payload)
    assert report["status"] == "WARN"
    assert "signals_data_blocked" in report["warnings"]


def test_report_pass_on_clean_completed_run():
    payload = {
        "status": "COMPLETED",
        "ingestion": {"status": "COMPLETE", "source": "MARKET_DATA_ENGINE"},
        "errors": [],
        "market_regime": {"status": "RISK_ON"},
        "signals": [{"state": "READY_FOR_NEXT_SESSION"}],
    }
    report = assess_report(payload)
    assert report["status"] == "PASS"
    assert report["warnings"] == []

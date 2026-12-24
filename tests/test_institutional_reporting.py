from institutional.reporting import assess_report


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
        "ingestion": {"status": "COMPLETE"},
        "errors": [],
        "market_regime": {"status": "RISK_ON"},
        "signals": [{"state": "READY_FOR_NEXT_SESSION"}],
    }
    report = assess_report(payload)
    assert report["status"] == "PASS"
    assert report["warnings"] == []

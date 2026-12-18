"""Deterministic signal boundary checks without any real market rows."""
import replay


def main():
    base = replay.load_base()
    replay.install_exit(base)

    def position(code="000001"):
        return dict(code=code, entry_price=100.0, risk_basis=100.0, pending=None,
                    armed=False, peak=0.0, partial_done=False)

    def close(p, value, profile, day, twice=False):
        base.close_signal(p, {"close": value}, (97., twice, 100.), profile, str(day))

    p = position()
    for day, value in enumerate((100., 101., 99., 98.), 1):
        close(p, value, "fail30", day)
        assert p["pending"] is None
    close(p, 97., "fail30", 5)
    assert p["pending"]["reason"] == "failed_followthrough"
    p = position()
    for day, value in enumerate((105., 100., 99., 98., 97.), 1):
        close(p, value, "fail30", day)
    assert p["pending"] is None  # reached half a limit early

    p = position("300001")
    for day, value in enumerate((120., 109., 110., 108.), 1):
        close(p, value, "protect30", day)
        assert p["pending"] is None
    close(p, 109., "protect30", 5)
    assert p["pending"]["reason"] == "profit_band_two_closes"

    p = position()
    close(p, 131., "failprotect30", 1, twice=True)
    assert p["pending"]["reason"] == "ma17_two_closes"
    p = position()
    close(p, 131., "failprotect30", 1)
    assert p["pending"]["reason"] == "profit30"

    p = position("300001")
    close(p, 139.99, "twoband", 1)
    assert p["pending"] is None
    close(p, 140., "twoband", 2)
    assert p["pending"]["reason"] == "twoband_profit"
    close(p, 100., "twoband", 3)  # previously signaled sell blocked at open
    assert p["pending"]["day"] == "2"

    p = position()
    p["risk_basis"] = 90.
    close(p, 99., "oneband", 1)
    assert p["pending"]["reason"] == "oneband_profit"
    print("exit boundary checks passed")


if __name__ == "__main__":
    main()

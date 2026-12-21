"""Signal boundary checks using invented price paths only."""
import replay
import run_tail


def main():
    ctx = replay.configure()
    base = ctx.load_base()
    ctx.install_exit(base)

    def position(code="000001"):
        return dict(code=code, risk_basis=100., entry_price=100., pending=None,
                    armed=False, peak=0., partial_done=False)

    def close(p, profile, value, day, *, low=None, previous_low=90., preclose=100., opening=None,
              atr=5., prior_activity=10000., volume=100., twice=False):
        row = dict(close=value, low=value if low is None else low, preclose=preclose,
                   open=value if opening is None else opening, volume=volume)
        base.close_signal(p, row, (95., twice, 100., previous_low, atr, prior_activity), profile, str(day))

    p = position()
    close(p, "ma17_only", 140., 1)
    assert p["pending"] is None
    close(p, "ma17_only", 140., 2, twice=True)
    assert p["pending"]["reason"] == "ma17_two_closes"

    p = position()
    close(p, "band_unsealed", 110., 1)
    assert p["pending"] is None
    close(p, "band_unsealed", 115., 2, preclose=110.)
    assert p["pending"]["reason"] == "band_unsealed_profit"

    p = position()
    close(p, "halfband_giveback", 105., 1)
    close(p, "halfband_giveback", 102.51, 2)
    assert p["pending"] is None
    close(p, "halfband_giveback", 102.5, 3)
    assert p["pending"]["reason"] == "halfband_half_gain_retrace"

    p = position()
    close(p, "band_step", 120., 1)
    assert p["profit_floor_gain"] == .1
    for day, value in enumerate((109., 110., 109.), 2):
        close(p, "band_step", value, day)
        assert p["pending"] is None
    close(p, "band_step", 108., 5)
    assert p["pending"]["reason"] == "band_step_two_closes"
    close(p, "band_step", 130., 6)
    assert p["pending"]["day"] == "5"  # a blocked exit remains pending

    p = position()
    close(p, "band_atr", 130., 1)
    assert p["profit_floor_gain"] == .2
    close(p, "band_atr", 119., 2, atr=10.)
    assert p["pending"] is None and p["profit_floor_gain"] == .2
    close(p, "band_atr", 118., 3, atr=15.)
    assert p["pending"]["reason"] == "band_atr_two_closes"

    p = position()
    close(p, "band_structure", 110., 1)
    close(p, "band_structure", 105., 2, previous_low=106., low=104.)
    close(p, "band_structure", 104., 3, previous_low=104.)
    assert p["pending"] is None and "profit_structure_watch" not in p
    close(p, "band_structure", 103., 4, previous_low=104., low=102.)
    close(p, "band_structure", 101., 5, previous_low=102.)
    assert p["pending"]["reason"] == "band_structure_two_lows"

    p = position()
    close(p, "band_distribution", 110., 1)
    close(p, "band_distribution", 105., 2, previous_low=106., opening=114., prior_activity=10500.)
    assert p["pending"] is None
    close(p, "band_distribution", 104., 3, previous_low=105., opening=108., prior_activity=10500., volume=110.)
    assert p["pending"]["reason"] == "band_high_activity_break_low"

    p = position("300001")
    close(p, "band_step", 119.99, 1)
    assert "profit_arm_day" not in p
    close(p, "band_step", 120., 2)
    assert p["profit_floor_gain"] == .1
    close(p, "band_step", 110., 3, twice=True)
    assert p["pending"]["reason"] == "ma17_two_closes"

    previous_install = ctx.install_exit
    base = ctx.load_base()
    run_tail.install_tail(base, previous_install)

    def tail_position(code="000001", qty=800):
        return position(code) | {"initial_quantity": qty, "remaining": qty}

    p = tail_position()
    close(p, "partial25_protect", 109.99, 1)
    assert p["pending"] is None
    close(p, "partial25_protect", 110., 2)
    assert p["pending"]["kind"] == "partial" and p["pending"]["quantity"] == 200
    close(p, "partial25_protect", 104., 3)
    assert p["pending"]["kind"] == "partial"
    p["pending"] = None
    p["partial_done"] = True
    p["remaining"] = 600
    for day, value in enumerate((104., 105., 104.), 4):
        close(p, "partial25_protect", value, day)
        assert p["pending"] is None
    close(p, "partial25_protect", 103., 7)
    assert p["pending"]["reason"] == "tail_profit_floor_two_closes"

    p = tail_position("688001", 300)
    close(p, "partial25_ma17", 120., 1)
    assert p["partial_unavailable"] and p["pending"] is None
    close(p, "partial25_ma17", 120., 2, twice=True)
    assert p["pending"]["reason"] == "ma17_two_closes"

    p = tail_position()
    close(p, "partial25_twoband", 110., 1)
    assert p["pending"]["kind"] == "partial"
    close(p, "partial25_twoband", 120., 2)
    assert p["pending"]["kind"] == "full"
    print("new full-exit boundary checks passed")


if __name__ == "__main__":
    main()

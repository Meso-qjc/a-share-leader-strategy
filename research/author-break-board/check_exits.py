"""Deterministic boundaries for the author-inspired study."""
import replay


def main():
    ctx = replay.configure()
    base = ctx.load_base()
    ctx.install_exit(base)
    def position(board=True, qty=800):
        return dict(code="000001", risk_basis=100., entry_price=100., pending=None,
                    armed=False, peak=0., partial_done=False, initial_quantity=qty, remaining=qty,
                    factors={"entry_routes": ["current_limit_leader" if board else "dual_yang_trend"]})
    def close(p, profile, value, previous, day, twice=False):
        base.close_signal(p, {"close":value,"preclose":previous}, (95., twice, 100., 90., 5., 1000.),profile,str(day))

    p=position()
    close(p,"route_unsealed",110.,100.,1)
    assert p["pending"] is None
    close(p,"route_unsealed",115.,110.,2)
    assert p["pending"]["reason"] == "first_unsealed_close"
    p=position(False)
    close(p,"route_unsealed",101.,100.,1)
    assert p["pending"] is None
    close(p,"all_unsealed",101.,100.,2)
    assert p["pending"] is not None

    p=position()
    close(p,"route_repair",95.,100.,1)
    close(p,"route_repair",100.,95.,2)
    assert p["pending"] is None and p["board_repair_requires_seal"]
    close(p,"route_repair",101.,100.,3)
    assert p["pending"]["reason"] == "recovery_not_followed_by_seal"
    p=position()
    close(p,"route_repair",105.,100.,1)
    close(p,"route_repair",110.,105.,2)
    assert p["pending"]["reason"] == "no_reseal_or_recovery"
    p=position()
    close(p,"route_repair",95.,100.,1)
    close(p,"route_repair",104.5,95.,2)
    assert p["pending"] is None and "board_repair_watch" not in p

    p=position()
    close(p,"route_quarter",105.,100.,1)
    assert p["pending"]["kind"] == "partial" and p["pending"]["quantity"] == 200
    close(p,"route_quarter",103.,105.,2)
    assert p["pending"]["kind"] == "full"  # unexecuted first sale superseded
    p=position(qty=300)
    close(p,"route_quarter",105.,100.,1)
    assert p["break_partial_unavailable"] and p["pending"]["kind"]=="full"
    p=position()
    close(p,"route_quarter",110.,100.,1,twice=True)
    assert p["pending"]["reason"]=="ma17_two_closes"
    print("break-board boundary checks passed")


if __name__ == "__main__":
    main()

"""Explicit route combinations after trend, identity, breadth and risk checks."""


def explicit_article_entry(history: dict, technical: dict, *, near_support: bool) -> dict:
    routes = []
    if technical.get('complete') is not True:
        return dict(allowed=False, priority=0, routes=[], reason='技术结构未完成')
    streak = history.get('streak', 0)
    max_streak = history.get('max_streak_20', 0)
    dual = technical.get('dual_yang', {}).get('confirmed') is True
    washout = technical.get('violent_washout', {}).get('confirmed') is True
    volume = technical.get('continuous_volume', {}).get('confirmed') is True
    reclaim = technical.get('ma10_pullback', {}).get('confirmed') is True
    if streak >= 2 and (volume or washout):
        routes.append(dict(id='current_limit_leader', priority=3, clauses='（三）2；（九）技术叠加优先',
            label='当前连板龙头＋连续放大量/洗盘结构'))
    if dual:
        routes.append(dict(id='dual_yang_trend', priority=3, clauses='（三）3；（八）；（九）技术叠加',
            label='双阳开泰＋上涨趋势'))
    if max_streak >= 2 and near_support and (reclaim or dual):
        routes.append(dict(id='two_board_support', priority=1, clauses='（四）；（九）支撑回踩',
            label='两板以上历史＋支撑附近回踩收复'))
    if not routes:
        return dict(allowed=False, priority=0, routes=[],
            reason='无原文明确入场组合；单独洗盘/历史连板洗盘扩展禁用')
    return dict(allowed=True, priority=max(r['priority'] for r in routes), routes=routes,
        reason='满足已定义的入场组合')

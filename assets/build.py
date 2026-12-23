#!/usr/bin/env python3
"""Draw the README pictures (assets/<name>.<ko|en>.svg).

Prices, times, scores and floors come from claude/routing/routing.json and codex/routing/gpt_rows.json, so run this
again after scripts/refresh.py --force changed them.

Usage: python3 -I assets/build.py [--check]   (--check: exit 1 if a picture is out of date)
"""
import json, math, os, sys
from html import escape

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
W = 880
BG, CARD, EDGE, INK, SOFT, GRAY = '#17110d', '#241a14', '#4a392e', '#f7efe9', '#c2b2a6', '#8d7d72'
RAMP = ['#a85a2a', '#d9682a', '#ff9a5c', '#ffd9bf']   # cheapest to most expensive model, one hue, checked on BG
STOP, GO, ASK = '#f0716c', '#4cc38a', '#f2b84b'
SANS = "-apple-system,BlinkMacSystemFont,'Segoe UI','Noto Sans KR','Noto Sans CJK KR','Apple SD Gothic Neo','Malgun Gothic',sans-serif"
MONO = "ui-monospace,SFMono-Regular,Menlo,Consolas,'DejaVu Sans Mono',monospace"

EFFORTS = ('low', 'medium', 'high', 'xhigh')
PLUGINS = {
    'claude': dict(
        db='claude/routing/routing.json', product='Claude Code',
        models=[('claude-haiku-5-5', 'Haiku 5.5'), ('claude-sonnet-5-6', 'Sonnet 5.6'), ('claude-opus-5-6', 'Opus 5.6'),
                ('claude-fable-5-2', 'Fable 5.2')],
        # request row order: easy, find, read, standard, tool loops, hard, architecture, critical review
        route=[('scout', 0, 'low'), ('reader', 1, 'low'), ('implementer', 1, 'medium'), ('extractor', 1, 'medium'),
               ('implementer-hard', 2, 'medium'), ('architect', 2, 'high'), ('reviewer', 2, 'xhigh')],
        bars=[('scout', 0, 'low'), ('reader', 1, 'low'), ('implementer, reviewer-lite', 1, 'medium'),
              ('implementer-hard, reviewer', 2, 'medium'), ('architect', 2, 'high'), ('reviewer (Critical)', 2, 'xhigh'), ('critical', 3, 'high')],
        fix=[('implementer', 1, 'medium'), ('implementer-hard', 2, 'medium'), ('implementer-hard,architect', 2, 'high'),
             ('implementer-hard,architect', 2, 'xhigh'), ('critical', 3, 'high')],
        fix_start=[['Standard'], ['Hard'], ['Architecture', 'Critical · Hardware'], [], []],
        review=[('reviewer-lite', 1, 'medium'), ('reviewer', 2, 'medium'), ('reviewer', 2, 'high'),
                ('reviewer', 2, 'xhigh'), ('reviewer', 3, 'high')],
        review_start=[['Standard'], ['Hard'], ['Architecture'], ['Critical · Hardware'], []]),
    'codex': dict(
        db='codex/routing/gpt_rows.json', product='Codex CLI',
        models=[('gpt-6-1-terra', 'GPT-6.1 Terra'), ('gpt-6-2-sol', 'GPT-6.2 Sol'), ('gpt-6-3-astra', 'GPT-6.3 Astra')],
        route=[('scout', 0, 'low'), ('reader', 0, 'high'), ('implementer', 0, 'high'), ('extractor', 1, 'medium'),
               ('implementer-hard', 1, 'medium'), ('implementer-high', 1, 'high'), ('reviewer-critical', 2, 'high')],
        bars=[('scout', 0, 'low'), ('reader, implementer', 0, 'high'), ('implementer-hard, reviewer', 1, 'medium'),
              ('implementer-high', 1, 'high'), ('astra-hard, reviewer-critical', 2, 'high'), ('architect', 2, 'xhigh')],
        fix=[('implementer', 0, 'high'), ('implementer-hard', 1, 'medium'), ('implementer-high', 1, 'high'),
             ('astra-hard', 2, 'high'), ('architect', 2, 'xhigh')],
        fix_start=[['Standard'], ['Hard'], ['Architecture'], ['Critical · Hardware'], []],
        review=[('reviewer-lite', 0, 'high'), ('reviewer', 1, 'medium'), ('reviewer-high', 1, 'high'),
                ('reviewer-critical', 2, 'high')],
        review_start=[['Standard'], ['Hard'], ['Architecture'], ['Critical · Hardware']]),
}
for p in PLUGINS.values():
    with open(os.path.join(ROOT, *p['db'].split('/')), encoding='utf-8') as f:
        p['db'] = json.load(f)
LANG, MISFITS = 'ko', []


def L(ko, en):
    return ko if LANG == 'ko' else en


def width(s, size, mono=False, bold=False):
    """Generous estimate; the reader's font is unknown."""
    per = [(1.0 if ord(c) >= 0x1100 else .61) if mono else
           .95 if ord(c) >= 0x1100 else .3 if c in " .,:;'|il" else .67 if c.isupper() or c.isdigit() else .56 for c in s]
    return sum(per) * size * (1.05 if bold else 1)


def t(x, y, s, size=14, fill=INK, bold=False, anchor='start', mono=False, fit=None):
    if fit is not None and width(s, size, mono, bold) > fit:
        MISFITS.append(f'{LANG}: "{s}" needs {width(s, size, mono, bold):.0f}px, has {fit}')
    return (f'<text x="{x:g}" y="{y:g}" font-size="{size}" fill="{fill}"' + (' font-weight="700"' if bold else '')
            + (f' text-anchor="{anchor}"' if anchor != 'start' else '')
            + (f' font-family="{escape(MONO)}"' if mono else '') + f'>{escape(s, quote=False)}</text>')


def box(x, y, w, h, fill=CARD, stroke=EDGE, r=10, extra=''):
    return f'<rect x="{x:g}" y="{y:g}" width="{w:g}" height="{h:g}" rx="{r}" fill="{fill}" stroke="{stroke}"{extra}/>'


def path(d, color, w=2, extra=''):
    return f'<path d="{d}" fill="none" stroke="{color}" stroke-width="{w}" stroke-linecap="round" stroke-linejoin="round"{extra}/>'


def neon(d, color, w=3):
    return path(d, color, w * 4, ' opacity=".16"') + path(d, color, w)


def arrow(x1, y1, x2, y2, color=GRAY):
    a = math.atan2(y2 - y1, x2 - x1)
    head = ' '.join(f'{x2 - 8 * math.cos(a + s):.1f},{y2 - 8 * math.sin(a + s):.1f}' for s in (.5, -.5))
    return path(f'M{x1:g} {y1:g}L{x2:g} {y2:g}', color) + f'<polygon points="{x2:g},{y2:g} {head}" fill="{color}"/>'


def svg(h, title, sub, body, desc):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {h}" width="{W}" height="{h}" role="img" '
            f'aria-labelledby="a b" font-family="{escape(SANS)}">\n<title id="a">{escape(title)}</title>\n'
            f'<desc id="b">{escape(desc)}</desc>\n' + box(.5, .5, W - 1, h - 1, BG, r=16) + '\n'
            + t(28, 44, title, 21, bold=True, fit=824) + '\n' + t(28, 69, sub, 14, SOFT, fit=824) + '\n'
            + '\n'.join(body) + '\n</svg>\n')


def model(p, i):
    return p['models'][i][1]


def short(p, i):
    return next(w for w in model(p, i).split() if w.isalpha())


def row(p, i, effort):
    return p['db']['models'][f"{p['models'][i][0]}-{effort}"]


def shade(p, i):
    return RAMP[i if len(p['models']) == 4 else i + 1]


# --- pictures --------------------------------------------------------------------------------------------------------

def route(p):
    asks = [(L('오타 하나 고쳐 줘', 'Fix this typo'), 'Easy'),
            (L('재시도 횟수 쓰는 곳을 전부 찾아 줘', 'Find every use of the retry limit'), L('찾기', 'Find')),
            (L('이 로그에서 오류만 뽑아 줘', 'Pull the errors out of this log'), L('읽기', 'Read')),
            (L('쿠폰 필드 추가해 줘. 테스트는 있어', 'Add a coupon field, tests exist'), 'Standard'),
            (L('메일에서 지난달 견적을 찾아 줘', "Find last month's quote in my mail"), L('메일·웹 조사', 'Mail and web')),
            (L('가끔 멈추는데 이유를 모르겠어', 'It hangs sometimes, no idea why'), 'Hard'),
            (L('DB 스키마를 새 구조로 옮겨 줘', 'Migrate the database schema'), 'Architecture'),
            (L('결제 배포 전에 리뷰해 줘', 'Review the payment deploy'), L('Critical 리뷰', 'Critical review'))]
    out, y0, pitch = [], 134, 56
    out += [t(28, 102, L('내가 한 말', 'What you type'), 13, SOFT), t(436, 102, L('종류와 난이도', 'Kind and difficulty'), 13, SOFT, anchor='middle'),
            t(590, 102, L('맡는 에이전트와 추론강도', 'Agent and reasoning effort'), 13, SOFT)]
    out.append(box(372, 112, 128, 8 * pitch - 12, r=14))
    ends, y = [], 112
    out.append(box(590, y, 262, 40))
    out.append(t(606, y + 25, L('메인 세션이 직접 처리', 'The main session does it'), 14, fit=236))
    ends.append((y + 20, GRAY))
    y += 54
    for i in range(len(p['models'])):
        agents = [(a, e) for a, m, e in p['route'] if m == i]
        if not agents:
            continue
        h = 34 + 30 * len(agents)
        out.append(box(590, y, 262, h) + f'<rect x="590" y="{y + 10}" width="4" height="{h - 20}" rx="2" fill="{shade(p, i)}"/>')
        out.append(t(606, y + 23, model(p, i), 14, bold=True))
        for k, (a, e) in enumerate(agents):
            ay = y + 47 + 30 * k
            out.append(t(606, ay, a, 14, mono=True, fit=160) + t(838, ay, e, 14, SOFT, anchor='end'))
            ends.append((ay - 5, shade(p, i)))
        y += h + 14
    assert len(ends) == len(asks)
    for k, ((ask, tier), (ey, color)) in enumerate(zip(asks, ends)):
        cy = y0 + pitch * k
        out.insert(0, neon(f'M500 {cy}C545 {cy} 545 {ey} 588 {ey}', color))
        out.append(path(f'M334 {cy}H372', GRAY) + box(28, cy - 20, 306, 40, r=20) + t(46, cy + 5, ask, 14, fit=276))
        out.append(t(436, cy + 5, tier, 14, bold=True, anchor='middle', fit=116))
    return svg(max(y, 112 + 8 * pitch) + 14, L(f'요청 하나가 가는 길: {p["product"]}', f'Where a request goes: {p["product"]}'),
               L('선이 밝을수록 비싼 모델이에요. 추론강도는 오른쪽에 적었어요.', 'The brighter the line, the more expensive the model. The effort is on the right.'),
               out, '; '.join(f'{a} > {k}' for a, k in asks))


def tiers():
    c, x = PLUGINS['claude'], PLUGINS['codex']
    rows = [('Critical', L('운영 배포, 결제, 보안, 데이터 손실, 최종 릴리스 리뷰인가요?', 'Production, payments, security, data loss, or a final review?'),
             L('잘못되면 바로 사용자나 데이터가 다치는 일', 'A mistake reaches users or data right away'), 'Opus high', 'Astra high', RAMP[2]),
            ('Architecture', L('구조를 바꾸나요?', 'Does it change the architecture?'),
             L('아키텍처 결정, 대형 리팩터, 스키마나 데이터 마이그레이션', 'Design decisions, major refactors, schema or data migrations'), 'Opus high', 'Sol high', RAMP[2]),
            ('Easy', L('파일 1-2개이고 답이 하나로 뻔한가요?', '1-2 files with one obvious answer?'),
             L('이름 바꾸기, 설정값, 문서, 작은 스타일 수정. 장비로 가는 값은 제외', 'Renames, config values, docs, style tweaks. Not values sent to a device'),
             L('메인 세션이 직접 처리', 'The main session does it'), '', GRAY),
            ('Hard', L('원인을 모르거나, 테스트가 없거나, 파일이 5개를 넘나요?', 'Unknown cause, no tests, or more than 5 files?'),
             L('동시성, 성능, 화면·3D·CAD, 장비로 가는 값도 여기', 'Also concurrency, performance, UI / 3D / CAD, values sent to a device'), 'Opus medium', 'Sol medium', RAMP[2]),
            ('Standard', L('나머지: 파일 2-5개, 할 일과 테스트가 분명한 일', 'The rest: 2-5 files with a clear spec and tests'),
             L('범위가 정해진 수정과 리뷰', 'A scoped change or review'), 'Sonnet medium', 'Terra high', RAMP[1])]
    for key, i in (('critical', 0), ('architecture', 1), ('hard', 3), ('standard', 4)):   # the stored picks are the truth
        for p, name in ((c, rows[i][3]), (x, rows[i][4])):
            m, e = name.lower().split()
            assert m in p['db']['tiers'][key]['pick'] and p['db']['tiers'][key]['pick'].endswith('-' + e), (key, name)
    out, pitch = [], 94
    for k, (tier, q, sub, cl, cx, color) in enumerate(rows):
        y = 94 + pitch * k
        if tier == 'Critical':
            cl += L(' (리뷰 xhigh)', ' (review xhigh)')
        out.append(box(28, y, 510, 66) + t(46, y + 28, q, 15, bold=True, fit=486) + t(46, y + 51, sub, 13, SOFT, fit=486))
        out.append(neon(f'M540 {y + 33}H586', color) + (t(563, y + 23, L('예', 'yes'), 12, SOFT, anchor='middle') if k < 4 else ''))
        out.append(box(590, y, 262, 66, stroke=color) + t(606, y + 28, tier, 16, bold=True))
        out.append(t(606, y + 51, f'{cl} · {cx}' if cx else cl, 13, SOFT, fit=242))
        if k < 4:
            out.append(arrow(60, y + 68, 60, y + pitch - 3) + t(74, y + 85, L('아니요', 'no'), 12, SOFT))
    return svg(94 + pitch * 5, L('난이도 정하기', 'Rating the difficulty'),
               L('위에서부터 물어보고, 처음 "예"가 나온 단계로 보내요. 오른쪽은 Claude · Codex의 첫 선택이에요.',
                 'Ask from the top and stop at the first yes. On the right: the first pick on Claude · Codex.'),
               out, '; '.join(f'{r[0]}: {r[1]}' for r in rows))


def cost(p):
    data = [(a, i, e, row(p, i, e)) for a, i, e in p['bars']]
    out, pitch, y0 = [], 50, 132
    panels = ((318, 240, 'cost_per_task', L('비용 (USD)', 'Cost (USD)'), lambda v: f'${v:.2f}'),
              (640, 150, 'sec_per_task', L('시간 (초)', 'Time (seconds)'), lambda v: f'{v:,.0f}'))
    for px, pw, key, name, fmt in panels:
        out.append(t(px, 106, name, 13, SOFT))
        top = max(r[key] for *_, r in data)
        for k, (a, i, e, r) in enumerate(data):
            y, w = y0 + pitch * k, max(3, r[key] / top * pw)
            q = min(4, w / 2)
            out.append(f'<path d="M{px} {y - 9}h{w - q:.1f}q{q:.1f} 0 {q:.1f} {q:.1f}v{18 - 2 * q:.1f}q0 {q:.1f} -{q:.1f} {q:.1f}h-{w - q:.1f}z" fill="{shade(p, i)}"/>')
            out.append(t(px + w + 8, y + 5, fmt(r[key]), 14))
        out.append(path(f'M{px} {y0 - 18}V{y0 + pitch * len(data) - 32}', EDGE, 1))
    for k, (a, i, e, r) in enumerate(data):
        y, last = y0 + pitch * k, k == len(data) - 1
        out.append(t(28, y - 2, a, 13, mono=True, fit=280))
        out.append(t(28, y + 16, f'{model(p, i)} {e}' + (L(' · 마지막 승급 때만', ' · last resort only') if last else ''), 13, SOFT, fit=280))
    h = y0 + pitch * len(data) + 6
    out.append(t(28, h, L(f'Artificial Analysis 지능 지수 작업 하나 기준, API 정가 ({p["db"]["source"]["fetched"]}). 내 작업의 청구액은 아니에요.',
                          f'Per Artificial Analysis Intelligence Index task at API list prices ({p["db"]["source"]["fetched"]}). Not your bill.'), 12, SOFT, fit=824))
    return svg(h + 22, L(f'작업 하나의 비용과 시간: {p["product"]}', f'Cost and time per task: {p["product"]}'),
               L('막대 색은 모델이에요. 비싼 모델일수록 밝아요.', 'Bar color is the model: the more expensive, the brighter.'), out,
               '; '.join(f'{a} ({model(p, i)} {e}) ${r["cost_per_task"]:.2f}, {r["sec_per_task"]:.0f} s' for a, i, e, r in data))


def picks(p, x0, x1, ticks, y_lo, names, calls):
    """Terminal-Bench against cost per task. names: model label offsets, calls: tier label offsets."""
    left, right, top, bottom, y_hi = 72, 852, 108, 508, .75
    X = lambda v: left + (math.log10(v) - math.log10(x0)) / (math.log10(x1) - math.log10(x0)) * (right - left)
    Y = lambda v: bottom - (v - y_lo) / (y_hi - y_lo) * (bottom - top)
    out = []
    for g in range(math.ceil(y_lo * 10 + .01), 8):
        out.append(path(f'M{left} {Y(g / 10):.1f}H{right}', '#2e231c', 1) + t(left - 10, Y(g / 10) + 4, f'{g / 10:.1f}', 12, SOFT, anchor='end'))
    out.append(path(f'M{left} {bottom}H{right}', EDGE, 1))
    for v in ticks:
        out.append(t(X(v), bottom + 20, f'${v:g}', 12, SOFT, anchor='middle'))
    out.append(t((left + right) / 2, bottom + 42, L('작업당 비용 (USD, 로그 눈금)', 'Cost per task (USD, log scale)'), 13, SOFT, anchor='middle'))
    for tier, dy in (('standard', -7), ('hard', 16), ('critical', -7)):
        f = float(p['db']['tiers'][tier]['floor'].split('>=')[1])
        out.append(path(f'M{left} {Y(f):.1f}H{right}', SOFT, 1.5, ' stroke-dasharray="6 5" opacity=".7"')
                   + t(left + 8, Y(f) + dy, L(f'{tier.capitalize()} 하한 {f:.2f}', f'{tier.capitalize()} floor {f:.2f}'), 12, SOFT))
    chosen = {}
    for tier, v in p['db']['tiers'].items():
        chosen.setdefault(v['pick'], []).append(tier.capitalize())
    marks = []
    for i, (key, name) in enumerate(p['models']):
        pts = [(e, row(p, i, e)) for e in EFFORTS]
        xy = [(X(r['cost_per_task']), Y(r['terminal_bench'])) for _, r in pts]
        out.append(path('M' + 'L'.join(f'{a:.1f} {b:.1f}' for a, b in xy), shade(p, i), 2))
        for (e, _), (a, b) in zip(pts, xy):
            tier = chosen.get(f'{key}-{e}')
            if tier:
                dx, dy, anchor = calls[tier[0]]
                marks.append(f'<circle cx="{a:.1f}" cy="{b:.1f}" r="15" fill="{shade(p, i)}" opacity=".25"/>'
                             f'<circle cx="{a:.1f}" cy="{b:.1f}" r="8" fill="{shade(p, i)}" stroke="{INK}" stroke-width="2"/>')
                marks.append(path(f'M{a:.1f} {b + (11 if dy > 0 else -11):.1f}L{a + dx:.1f} {b + dy + (-14 if dy > 0 else 6):.1f}', INK, 1))
                marks.append(t(a + dx, b + dy, ' · '.join(x + '*' * (x == 'Architecture') for x in tier) + f': {short(p, i)} {e}', 14, bold=True, anchor=anchor))
            else:
                out.append(f'<circle cx="{a:.1f}" cy="{b:.1f}" r="5" fill="{shade(p, i)}" stroke="{BG}" stroke-width="2"/>')
        dx, dy, anchor = names[i]
        out.append(t(xy[-1][0] + dx, xy[-1][1] + dy, name, 13, SOFT, anchor=anchor))
    return svg(608, L(f'등급별 모델 고르기: {p["product"]}', f'Picking a model per tier: {p["product"]}'),
               L('점선(품질 하한)을 넘는 것 중 가장 왼쪽, 곧 가장 싼 것을 골라요. 세로축은 코딩 시험 Terminal-Bench 점수예요.',
                 'The leftmost (cheapest) point above the dashed quality floor wins. Vertical: Terminal-Bench, a coding test.'),
               out + marks + [t(28, 574, L('선 하나가 모델 하나예요. 점은 low, medium, high, xhigh 순서예요. max는 고르지 않아서 뺐어요.',
                                           'One line per model; its points are low, medium, high, xhigh. max is never picked, so it is left out.'), 12, SOFT, fit=824),
                              t(28, 592, L(f'* Architecture는 지능 지수 하한 {p["db"]["tiers"]["architecture"]["floor"].split(">=")[1].strip()}으로 따로 골라요. 출처: Artificial Analysis, {p["db"]["source"]["fetched"]}.',
                                           f'* Architecture has its own floor: Intelligence Index {p["db"]["tiers"]["architecture"]["floor"].split(">=")[1].strip()}. Source: Artificial Analysis, {p["db"]["source"]["fetched"]}.'), 12, SOFT, fit=824)],
               '; '.join(f'{" / ".join(v)}: {k}' for k, v in chosen.items()))


def escalation(p):
    out = []

    def stairs(y, title, steps, starts, twice):
        out.append(t(28, y, title, 15, bold=True, fit=824))
        base, w = y + 166, 138
        for i, ((agent, m, e), start) in enumerate(zip(steps, starts)):
            x, top = 28 + 144 * i, base - 70 - 16 * i
            out.append(f'<rect x="{x}" y="{top}" width="{w}" height="{base - top}" fill="{CARD}"/>' + neon(f'M{x + 2} {top}H{x + w - 2}', shade(p, m)))
            out.append(t(x + 12, top + 25, f'{short(p, m)} {e}', 14, bold=True, fit=w - 16)
                       + ''.join(t(x + 12, top + 45 + 17 * k, a, 12, SOFT, mono=True, fit=w - 12) for k, a in enumerate(agent.split(','))))
            if twice and i == len(steps) - 1:
                before = f'{short(p, steps[-2][1])} {steps[-2][2]}'
                for k, s in enumerate(L((f'{before}가', '두 번 실패했을 때만'), (f'once {before}', 'has failed twice'))):
                    out.append(t(x + 12, base - 28 + 17 * k, s, 12, ASK, fit=w - 14))
            for k, s in enumerate(reversed(start)):
                fy = top - 14 - 20 * k
                out.append(f'<path d="M{x + 12} {fy - 9}l8 5l-8 5z" fill="{INK}"/>' + t(x + 26, fy, s, 12, INK, fit=w - 20))
        x = 28 + 144 * len(steps)
        out.append(box(x, base - 70, 852 - x if len(steps) == 5 else 108, 70, stroke=STOP, r=8))
        for k, s in enumerate(L(('멈추고', '알려요'), ('Stop and', 'report')),):
            out.append(t(x + 14, base - 41 + 20 * k, s, 13, INK))
    stairs(108, L('구현', 'Implementation'), p['fix'], p['fix_start'], True)
    stairs(320, L('리뷰 (끝까지 읽기 전용 에이전트)', 'Review (read-only agents all the way)'), p['review'], p['review_start'], False)
    return svg(510, L(f'실패하면 한 칸씩: {p["product"]}', f'One step up per failure: {p["product"]}'),
               L('▶ 표시에서 시작해요. 실패하면 같은 에이전트가 한 번 고치고, 그래도 안 되면 오른쪽 칸으로 올려요.',
                 'Start at the ▶ mark. After a failure the same agent gets one fix, then the work moves one step right.'),
               out, ' > '.join(f'{a.replace(",", " / ")} {model(p, m)} {e}' for a, m, e in p['fix']))


def lifecycle():
    main = L('메인 세션', 'Main session')
    cards = [(0, 0, 212, L('1. 정하기', '1. Agree'), L(['목표와 성공 기준', '하지 않을 일', '고쳐도 되는 파일', '검사 명령'],
                                                    ['Goal, success criteria', 'Non-goals', 'Allowed files', 'Check command']), main, GRAY),
             (1, 0, 212, L('2. 맡기기', '2. Delegate'), L(['난이도에 맞는 모델로', '읽을 파일과 범위를 적음', '결론은 path:line으로'],
                                                       ['On the model that fits', 'Names files and range', 'Report with path:line']), L('메인 → 구현 에이전트', 'Main → implementer'), RAMP[1]),
             (2, 0, 98, L('3. 확인', '3. Check'), L(['바뀐 코드를 직접 읽음', '전체 검사를 한 번 돌림'], ['Read the diff', 'Run the full checks once']), main, GRAY),
             (2, 114, 98, L('3. 리뷰', '3. Review'), L(['만들지 않은 에이전트가 봄', '코드는 못 고침'], ['By an agent that did not', 'write it. It cannot edit']), L('리뷰 에이전트', 'Reviewer'), RAMP[2]),
             (3, 0, 212, L('4. 비우기', '4. Clear'), L(['작업이 끝나면 /clear', '다음 일은 가벼운', '세션에서 시작'], ['/clear when done', 'The next task starts', 'in a light session']), L('나', 'You'), INK)]
    out, w, gap, top = [], 184, 29, 100
    for col, dy, h, head, lines, who, color in cards:
        x, y = 28 + (w + gap) * col, top + dy
        out.append(box(x, y, w, h) + neon(f'M{x + 14} {y}H{x + w - 14}', color))
        if h > 98:
            out.append(t(x + 14, y + 32, head, 16, bold=True) + t(x + 14, y + h - 16, who, 12, SOFT, fit=w - 18))
        else:
            out.append(t(x + 14, y + 27, head, 15, bold=True) + t(x + w - 12, y + 27, who, 12, SOFT, anchor='end', fit=w - 76))
        out += [t(x + 14, y + (60 if h > 98 else 53) + 22 * k, s, 13, INK, fit=w - 18) for k, s in enumerate(lines)]
    for x in (28 + w, 28 + 2 * w + gap, 28 + 3 * w + 2 * gap):
        out.append(arrow(x + 4, top + 106, x + gap - 4, top + 106))
    a, b, y = 28 + (w + gap) * 2 + w / 2, 28 + (w + gap) + w / 2, top + 212
    out.append(path(f'M{a} {y + 4}V{y + 26}H{b}', STOP) + arrow(b, y + 26, b, y + 5, STOP))
    out.append(t(a + 14, y + 31, L('걸리면 한 번 고치고, 그다음엔 한 단계 올려요', 'Problem found: one fix, then one step up'), 13, SOFT, fit=852 - a - 14))
    return svg(362, L('맡긴 일 하나가 끝나기까지', 'The life of one delegated task'),
               L('검사 명령이 없으면 맡기지 않아요. 확인과 리뷰는 동시에 해요.', 'No check command, no delegation. Check and review run at the same time.'), out,
               '; '.join(f'{c[3]}: {", ".join(c[4])}' for c in cards))


def guard():
    ok, no, ask = (GO, L('통과', 'Allowed')), (STOP, L('막음', 'Blocked')), (ASK, L('먼저 물어봄', 'Asks you'))
    rows = [('reviewer', 'git diff main', ok, L('읽기', 'reading')),
            ('reviewer', 'rm -rf src/', no, L('리뷰어는 파일을 못 바꿈', 'reviewers change nothing')),
            ('reviewer', 'git push', no, L('리뷰어는 git을 못 바꿈', 'no pushing from a review')),
            ('researcher', 'pip install requests', no, L('조사 담당도 읽기 전용', 'read-only too')),
            ('implementer', 'pytest -q tests/', ok, L('테스트', 'tests')),
            ('implementer-hard', 'ssh robot ls', no, L('다른 컴퓨터 접속 금지', 'no other machines')),
            ('implementer-hard', 'cansend can0 123#00', no, L('실제 장비 명령 금지', 'no device commands')),
            (L('에이전트 호출', 'agent call'), 'effort: "max"', ask, L('가장 비싼 설정', 'the costliest setting'))]
    out, y0, pitch, gate = [], 128, 44, 492
    out += [t(28, 100, L('누가', 'Who'), 13, SOFT), t(196, 100, L('무엇을', 'What'), 13, SOFT), t(gate, 100, L('가드', 'Guard'), 13, SOFT, anchor='middle')]
    out.append(box(gate - 9, 110, 18, pitch * len(rows) - 8, fill='#3a2a20', r=9))
    for k, (who, cmd, (color, word), why) in enumerate(rows):
        y = y0 + pitch * k
        out.append(t(28, y + 5, who, 13, SOFT, mono=who.isascii() and ' ' not in who, fit=160) + box(190, y - 16, 230, 32, r=8) + t(204, y + 5, cmd, 13, mono=True, fit=210))
        if word == no[1]:
            out.append(path(f'M424 {y}H{gate - 16}', color) + path(f'M{gate - 5} {y - 5}l10 10m0 -10l-10 10', color, 3))
        else:
            out.append(path(f'M424 {y}H{gate - 14}', color) + arrow(gate + 12, y, 536, y, color)
                       + (path(f'M{gate - 5} {y}l4 4l7 -8', color, 3) if word == ok[1] else t(gate, y + 5, '?', 15, color, bold=True, anchor='middle')))
        out.append(t(548, y + 5, word, 14, color, bold=True) + t(644, y + 5, why, 13, SOFT, fit=208))
    h = y0 + pitch * len(rows) + 6
    out.append(t(28, h, L('메인 세션과 다른 에이전트는 건드리지 않아요. 실수를 잡는 장치이지 샌드박스는 아니에요.',
                          'The main session and other agents are left alone. It catches mistakes; it is not a sandbox.'), 13, SOFT, fit=824))
    return svg(h + 24, L('가드가 하는 일 (Claude Code)', 'What the guard does (Claude Code)'),
               L('이 플러그인의 에이전트가 명령을 돌리기 직전에 확인해요.', "Checks each command right before one of this plugin's agents runs it."),
               out, '; '.join(f'{w}: {c} - {v[1]}' for w, c, v, _ in rows))


def hardware():
    c, x = PLUGINS['claude'], PLUGINS['codex']
    cards = [(28, 190, L('장비로 가는 값이 바뀜', 'Device values change'),
              L(['명령값, 리밋', '정지·안전 경로', '펌웨어, 제어 주기', '캘리브레이션', '장비 버스 (CAN 등)', '제작용 CAD 치수'],
                ['Command values, limits', 'Stop and safety paths', 'Firmware, loop timing', 'Calibration', 'Device buses (CAN, ...)', 'Fabrication CAD sizes']), '', EDGE),
             (240, 190, L('구현', 'Implement'),
              L(['Critical 등급 모델', '시뮬레이션과', '오프라인 테스트만'], ['Starts on the', 'Critical pick', 'Simulation and', 'offline tests only']), 'Opus high · Astra high', RAMP[2]),
             (452, 190, L('다른 에이전트가 리뷰', 'Separate review'),
              L(['리밋과 포화', '비상 정지', '타임아웃, 링크 끊김', '단위와 좌표계', '모든 실패는 정지로'],
                ['Limits, saturation', 'Emergency stop', 'Timeouts, lost links', 'Units and frames', 'Every failure stops']), 'Opus xhigh · Astra high', RAMP[2]),
             (692, 160, L('실제 장비 시험', 'Real-device test'),
              L(['사람이 승인하고', '직접 돌림'], ['Approved and run', 'by a person']), '', GO)]
    out = []
    for i, (cx, w, head, lines, pick, color) in enumerate(cards):
        out.append(box(cx, 122, w, 204, stroke=color) + t(cx + 14, 150, head, 14, bold=True, fit=w - 18))
        out += [t(cx + 14, 178 + 21 * k, s, 13, INK, fit=w - 18) for k, s in enumerate(lines)]
        if pick:
            out.append(t(cx + 14, 312, pick, 12, SOFT, fit=w - 18))
        if i < 3:
            nx = cards[i + 1][0]
            out.append(arrow(cx + w + 3, 224, nx - 3, 224))
    out.append(path('M667 96V340', STOP, 2, ' stroke-dasharray="6 6"'))
    out.append(t(655, 108, L('에이전트는 여기까지', 'Agents stop here'), 13, STOP, bold=True, anchor='end') + t(692, 108, L('여기부터 사람', 'People only'), 13, GO, bold=True))
    out.append(t(28, 364, L('프로필을 꺼도 에이전트는 실제 장비에 명령을 보내지 않고, 장비로 가는 값을 바꾸면 최소 Hard예요.',
                            'Profile on or off, agents never command a real device, and a change to device values is at least Hard.'), 13, SOFT, fit=824))
    return svg(388, L('Hardware 프로필', 'The Hardware profile'),
               L('로봇, 장비, 펌웨어 코드를 다룰 때 한 줄로 켜요. 기본은 꺼져 있어요.', 'One line turns it on for robot, machine and firmware code. Off by default.'),
               out, '; '.join(f'{h}: {", ".join(ls)}' for _, _, h, ls, _, _ in cards))


def build():
    global LANG
    files = {}
    c, x = PLUGINS['claude'], PLUGINS['codex']
    for LANG in ('ko', 'en'):
        for name, draw in {
            'route-claude': lambda: route(c), 'route-codex': lambda: route(x), 'tiers': tiers,
            'cost-claude': lambda: cost(c), 'cost-codex': lambda: cost(x),
            'picks-claude': lambda: picks(c, .15, 25, (.2, .5, 1, 2, 5, 10, 20), .1,
                                          [(12, 5, 'start'), (12, 8, 'start'), (14, 5, 'start'), (0, 26, 'middle')],
                                          {'Standard': (-20, -38, 'end'), 'Hard': (-40, -52, 'end'), 'Architecture': (16, -44, 'start')}),
            'picks-codex': lambda: picks(x, .06, 6, (.1, .2, .5, 1, 2, 5), .1,
                                         [(12, 5, 'start'), (12, 14, 'start'), (12, 5, 'start')],
                                         {'Standard': (22, 46, 'start'), 'Hard': (-24, -30, 'end'), 'Architecture': (-10, -42, 'middle'), 'Critical': (0, -48, 'middle')}),
            'escalation-claude': lambda: escalation(c), 'escalation-codex': lambda: escalation(x),
            'lifecycle': lifecycle, 'guard': guard, 'hardware': hardware,
        }.items():
            files[f'{name}.{LANG}.svg'] = draw()
    return files


if __name__ == '__main__':
    stale, files = [], build()
    if MISFITS:
        sys.exit('text does not fit: ' + '; '.join(MISFITS))
    for name, text in files.items():
        dst = os.path.join(HERE, name)
        old = open(dst, encoding='utf-8').read() if os.path.exists(dst) else None
        if old != text:
            stale.append(name)
            if '--check' not in sys.argv:
                with open(dst, 'w', encoding='utf-8') as f:
                    f.write(text)
    if '--check' in sys.argv and stale:
        sys.exit('out of date, run python3 -I assets/build.py: ' + ', '.join(stale))
    print('updated: ' + ', '.join(stale) if stale else 'up to date')

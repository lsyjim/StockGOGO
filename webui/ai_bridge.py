"""AI 判讀橋接：流程與舊介面 ai_panel.AIInterpretPanel.start 相同
（build_history_context → build_ai_report → build_prompt → run_interpretation →
finalize_response → save_ai_interpretation），全部呼叫 ai_interpreter / report_formatter。

差異只有一點：新介面還沒有「AI 登入／安裝」畫面（列入待設計清單），
所以未安裝或未登入時不跳對話框，而是回傳錯誤，請使用者到舊介面完成登入。
"""

import datetime
import json

from webui import db_path
from webui import snapshot_service as S
from webui.db_safe import query as db_safe_query
from webui.analysis import get_db
from webui.serialize import to_jsonable

LOGIN_HINT = "新介面的「AI 判讀設定（登入／安裝）」尚未設計，請先在舊介面的 AI 判讀中完成登入後再試。"


def _ai():
    import ai_interpreter as AI
    return AI


def config():
    AI = _ai()
    s = AI.load_settings()
    provs = {}
    for key in AI.PROVIDERS:
        conf = (s.get('providers') or {}).get(key, {})
        provs[key] = {'label': AI.PROVIDER_LABELS[key], 'models': list(conf.get('models') or []),
                      'default_model': conf.get('default_model') or '',
                      'enabled': conf.get('enabled', True)}
    lu = s.get('last_used') or {}
    prov = lu.get('provider') or s.get('default_provider') or 'claude'
    if prov not in AI.PROVIDERS:
        prov = 'claude'
    return {'providers': provs, 'provider': prov,
            'model': lu.get('model') if lu.get('provider') == prov else None,
            'mode': lu.get('mode') if lu.get('mode') in AI.MODES else 'full',
            'modes': [{'key': k, 'label': AI.MODE_LABELS[k]} for k in AI.MODES],
            'web_enabled': bool(s.get('web_enabled', True))}


def set_web_enabled(on):
    _ai().update_settings(lambda st: st.__setitem__('web_enabled', bool(on)))
    return True


def status(provider, force=False):
    AI = _ai()
    try:
        info = AI.get_provider(provider).get_status(force=bool(force))
        st, msg = info.status, getattr(info, 'message', '') or ''
    except Exception as e:
        st, msg = AI.NOT_LOGGED_IN, str(e)
    web = None
    if st != AI.NOT_INSTALLED:
        try:
            ok, why = AI.get_provider(provider).web_capability()
            web = {'ok': bool(ok), 'reason': why or ''}
        except Exception as e:
            web = {'ok': False, 'reason': str(e)}
    label = {AI.READY: '已就緒', AI.NOT_LOGGED_IN: '未登入', AI.NOT_INSTALLED: '未安裝'}.get(st, st)
    return {'status': st, 'label': label, 'message': msg, 'web': web}


def previous_view(symbol):
    from report_formatter import get_previous_view
    try:
        return to_jsonable(get_previous_view(symbol, datetime.date.today().isoformat(), db_path=db_path()))
    except Exception:
        return None


def _conclusion(text):
    from report_formatter import extract_one_line_conclusion
    try:
        return extract_one_line_conclusion(text) or ''
    except Exception:
        return ''


def usage_with_cost(usage, provider, model, prices=None):
    """整理 token 用量並估算美元成本（純顯示，不影響判讀）。

    - Claude CLI 直接回報 total_cost_usd → 原樣顯示（API 牌價換算；訂閱帳號不會另外扣款）。
    - 其他情況依 webui_settings.json 的 ai_price_usd_per_1m[模型] 估算；沒設定單價就不估。
    """
    if not usage:
        return None
    u = dict(usage)
    if u.get('cost_usd') is not None:
        u['cost_note'] = 'CLI 回報（依 API 牌價換算，訂閱帳號不另計費）'
        return u
    if prices is None:
        from webui import settings
        prices = settings.ai_prices()
    p = prices.get(model or '') or prices.get(provider) or {}
    try:
        if 'input' in p and 'output' in p and u.get('input_tokens') is not None and u.get('output_tokens') is not None:
            u['cost_usd'] = (u['input_tokens'] * float(p['input']) + u['output_tokens'] * float(p['output'])) / 1e6
            u['cost_source'] = 'estimate'
        elif 'blended' in p and u.get('total_tokens'):
            u['cost_usd'] = u['total_tokens'] * float(p['blended']) / 1e6
            u['cost_source'] = 'estimate'
    except (TypeError, ValueError):
        u['cost_usd'] = None
    if u.get('cost_usd') is None:
        u['cost_note'] = '未設定此模型單價（webui_settings.json → ai_price_usd_per_1m）'
    else:
        u['cost_note'] = '依 webui_settings.json 單價估算'
    return u


def _period_md(history):
    """區間變化摘要（report_formatter.format_period_change_md，程式計算，非 AI）。"""
    if not history or not history.get('period'):
        return None
    try:
        from report_formatter import format_period_change_md
        return format_period_change_md(history['period'])
    except Exception:
        return None


def interpret(job, symbol, provider, model, mode, question='', web=True, use_history=True):
    AI = _ai()
    from report_formatter import build_ai_report, build_history_context
    snap = S.get_snapshot(symbol, with_result=True)       # 報告資料一律讀共用快照
    if not snap:
        raise ValueError("請先分析這檔股票（主畫面選取或開啟完整報告）再進行 AI 判讀")
    result, verdict = snap['result'], snap['verdict']
    mode = mode if mode in AI.MODES else 'full'
    model = (model or '').strip()
    question = (question or '').strip()
    AI.update_settings(lambda s: s.__setitem__('last_used', {'provider': provider, 'model': model, 'mode': mode}))
    prov = AI.get_provider(provider)
    is_hist = bool(result.get('is_historical'))
    a_date = (result.get('analysis_date') if is_hist else None) or verdict.get('data_date') \
        or datetime.date.today().isoformat()
    cancel = AI.CancelToken()
    job.on_cancel = cancel.cancel
    meta = {'provider': provider, 'provider_label': AI.PROVIDER_LABELS.get(provider, provider),
            'model': model, 'mode': mode, 'mode_label': AI.MODE_LABELS.get(mode, mode),
            'question': question, 'symbol': symbol, 'analysis_kind': snap['mode'], 'analysis_at': snap['generated_at'],
            'snapshot_version': snap['version'], 'snapshot_stamp': snap['stamp']}

    history = None
    if use_history:
        job.update("整理區間變化中…")
        try:
            history = build_history_context(symbol, a_date, db_path=db_path())
        except Exception as e:
            print(f"[AI] 區間變化計算失敗：{e}")
    report_md = build_ai_report(result, verdict, history=history)
    want_web, web_note = bool(web), ''
    if want_web:
        ok, why = prov.web_capability()
        if not ok:
            want_web, web_note = False, why
    theme = ((verdict.get('evidence') or {}).get('theme') or {}).get('theme_name') or ''
    web_scope = {'symbol': symbol, 'name': verdict.get('name') or result.get('name') or '',
                 'theme': theme, 'start': (history or {}).get('start_date'), 'end': a_date}
    prompt = AI.build_prompt(report_md, mode, question, a_date, is_hist, web=want_web,
                             web_scope=web_scope, has_history=bool(history))
    settings = AI.load_settings()
    timeout = int((settings.get('web_timeout_sec') or AI.WEB_TIMEOUT) if want_web
                  else (settings.get('timeout_sec') or AI.DEFAULT_TIMEOUT))
    meta.update({'web': want_web, 'web_note': web_note,
                 'gap': (history or {}).get('gap_trading_days'),
                 'branch': (history or {}).get('branch'),
                 'included_previous': bool((history or {}).get('included_previous')),
                 'period_change': _period_md(history),
                 'previous': (history or {}).get('previous')})
    job.update(f"{meta['provider_label']} 判讀中…" + ("（含網路查詢，約 1–3 分鐘）" if want_web else ""))
    try:
        res = AI.run_interpretation(prov, prompt, model, timeout, cancel,
                                    ensure_install=None, ensure_login=None, web=want_web)
    except AI.AIError as e:
        msg = e.message
        if e.kind in (AI.ERR_NOT_LOGGED_IN, AI.ERR_NOT_INSTALLED):
            msg += "\n" + LOGIN_HINT
        elif e.kind == AI.ERR_OTHER and e.detail and e.detail not in msg:
            msg += f"\n\n{e.detail[:500]}"
        return {'ok': False, 'kind': e.kind, 'message': msg,
                'other_provider': AI.other_provider(provider),
                'other_label': AI.PROVIDER_LABELS[AI.other_provider(provider)], 'meta': meta}
    meta['web'] = res.web_used
    if res.web_note:
        meta['web_note'] = res.web_note
    body, sources = AI.finalize_response(res.text, res.web_used, meta['gap'], fresh=meta['branch'] == 'fresh')
    saved, save_error = True, None
    try:
        from webui.db_safe import with_retry
        with_retry(get_db().save_ai_interpretation, symbol, a_date, provider, model, mode, question,
                   res.prompt_chars, body, round(res.elapsed, 2), web_enabled=res.web_used, sources=sources,
                   gap_trading_days=meta['gap'], included_previous=meta['included_previous'])
        try:
            rid = db_safe_query("SELECT MAX(id) FROM ai_interpretations WHERE symbol = ?", (symbol,))
            if rid and rid[0][0]:
                S.record_ai_version(rid[0][0], symbol, snap['version'])
        except Exception as e:
            print(f"[AI] 快照版本紀錄失敗：{e}")
    except Exception as e:
        saved, save_error = False, str(e)
        print(f"[AI] 判讀結果存檔失敗：{e}")
    meta['usage'] = usage_with_cost(getattr(res, 'usage', None), provider, model)
    meta['prompt_chars'] = res.prompt_chars
    meta.update({'elapsed': round(res.elapsed, 1), 'created_at': datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
                 'analysis_date': a_date})
    return to_jsonable({'ok': True, 'text': body, 'sources': sources, 'meta': meta,
                        'conclusion': _conclusion(body), 'saved': saved, 'save_error': save_error})


def history(symbol, limit=50):
    AI = _ai()
    rows = get_db().get_ai_interpretations(symbol, limit=limit)
    try:
        used = S.ai_versions(symbol)
        cur = (S.get_snapshot(symbol) or {}).get('version')
    except Exception:
        used, cur = {}, None
    out = []
    for r in rows:
        try:
            sources = json.loads(r.get('sources') or '[]')
        except Exception:
            sources = []
        out.append({
            'id': r.get('id'), 'created_at': r.get('created_at', ''),
            'provider': r.get('provider'), 'provider_label': AI.PROVIDER_LABELS.get(r.get('provider'), r.get('provider')),
            'model': r.get('model') or '', 'mode': r.get('mode'),
            'mode_label': AI.MODE_LABELS.get(r.get('mode'), r.get('mode')),
            'analysis_date': r.get('analysis_date'), 'question': r.get('question') or '',
            'response': r.get('response') or '', 'elapsed': r.get('elapsed_sec'),
            'conclusion': _conclusion(r.get('response') or ''),
            'web': r.get('web_enabled'), 'gap': r.get('gap_trading_days'),
            'included_previous': r.get('included_previous'), 'sources': sources,
            'snapshot_version': used.get(r.get('id')),
            # 判讀後快照已更新（或判讀早於快照機制）→ 顯示「根據舊版報告」
            'outdated': bool(cur and used.get(r.get('id')) != cur),
        })
    return to_jsonable(out)

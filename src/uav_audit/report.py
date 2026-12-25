"""Standalone offline HTML audit report generator (Cool Blue-Slate industrial styling, zero CDN)."""

from __future__ import annotations

import html
from datetime import UTC, datetime
from typing import Any

from uav_audit import __version__
from uav_audit.audit_log import scrub_secrets

ANALYTICAL_MODEL_DISCLAIMER = (
    "解析模型適用邊界聲明：本報告係依據 vortra-core v1.1.1-General L1 低維度解析物理模型（BOM 口徑）計算，"
    "僅供概念設計階段之紅隊稽核與參數權衡參考，不可取代高階 CFD/FEA 分析或結構靜力／實機飛試驗證。"
)

_KPI_ROWS: tuple[tuple[str, str, str, str], ...] = (
    ("sf_spar", "主樑 Tsai-Hill 安全係數 (SF_spar)", "-", ">= 2.0"),
    ("sf_buck", "主樑局部挫屈係數 (SF_buck)", "-", ">= 1.5"),
    ("theta_boom_deg", "尾桁扭轉角 (theta_boom)", "deg", "<= 2.0"),
    ("sf_skin_90", "高濕蒙皮安全係數 (SF_skin,90)", "-", ">= 2.0"),
    ("sm_c1", "滿載靜穩定裕度 (SM_C1)", "MAC", "[0.08, 0.15]"),
    ("sm_c3", "空載靜穩定裕度 (SM_C3)", "MAC", "[0.08, 0.18]"),
    ("v_stall_ms", "失速速度 (V_stall)", "m/s", "<= 12.0"),
    ("l_over_d", "巡航升阻比 (L/D)", "-", ">= 10.0 (WARN)"),
    ("t_real_min", "實際續航時間 (t_real)", "min", ">= 30.0"),
    ("roc_s0_ms", "海平面爬升率 (ROC)", "m/s", "> 0.0"),
    ("oew_kg", "操作空重 (OEW)", "kg", "<= 4.0"),
    ("w_act_kg", "實際起飛重量 (W_act)", "kg", "<= MTOW_limit"),
    ("m_batt_kg", "電池質量 (m_batt)", "kg", "BOM 聯動"),
    ("mtow_limit_kg", "最大起飛重量上限 (MTOW_limit)", "kg", "固定紅線"),
)


def _esc(value: Any) -> str:
    return html.escape(scrub_secrets(str(value)), quote=True)


def _fmt_num(value: Any, decimals: int = 4) -> str:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return "-"
    return f"{num:.{decimals}f}"


def _fmt_delta(before: Any, after: Any, decimals: int = 4) -> str:
    try:
        diff = float(after) - float(before)
    except (TypeError, ValueError):
        return "-"
    if abs(diff) < 1e-9:
        return "0.0000" if decimals == 4 else f"{0.0:.{decimals}f}"
    sign = "+" if diff > 0 else ""
    return f"{sign}{diff:.{decimals}f}"


def _render_redline_list(items: list[str], empty_label: str, badge_class: str, badge_text: str) -> str:
    if not items:
        return f'<p class="muted">{_esc(empty_label)}</p>'
    rows = "".join(
        f'<li><span class="badge {badge_class}">{_esc(badge_text)}</span> '
        f'<code class="mono">{_esc(item)}</code></li>'
        for item in items
    )
    return f'<ul class="redline-list">{rows}</ul>'


def render_html_report(state: dict[str, Any]) -> str:
    """Render a self-contained offline HTML report from an AuditSession state dict."""
    generated_utc = datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S UTC")
    baseline = state.get("baseline") or {}
    current = state.get("current") or baseline
    base_kpis: dict[str, Any] = baseline.get("kpis") or {}
    curr_kpis: dict[str, Any] = current.get("kpis") or {}
    base_redlines: dict[str, Any] = baseline.get("redlines") or {}
    curr_redlines: dict[str, Any] = current.get("redlines") or {}
    delta: dict[str, Any] | None = state.get("delta")
    applied_patches: list[dict[str, Any]] = list(state.get("applied_patches") or [])
    decisions: list[dict[str, Any]] = list(state.get("decisions") or [])
    is_modified = bool(state.get("is_modified"))

    config_name = _esc(current.get("config_name") or baseline.get("config_name") or "sample_uav_baseline")
    caliber = _esc(current.get("caliber") or baseline.get("caliber") or "bom")

    infeasible = bool(delta and delta.get("infeasible"))
    infeasible_reasons: list[str] = list((delta or {}).get("infeasible_reasons") or [])

    if infeasible:
        overall_badge = '<span class="badge badge-danger">INFEASIBLE 不可行</span>'
    elif curr_redlines.get("hard_passed"):
        overall_badge = '<span class="badge badge-ok">PASS 全數通過</span>'
    else:
        fail_cnt = len(curr_redlines.get("open_fails") or [])
        overall_badge = f'<span class="badge badge-danger">FAIL 尚有 {fail_cnt} 項紅線違規</span>'

    infeasible_banner_html = ""
    if infeasible:
        reason_items = "".join(f"<li>{_esc(reason)}</li>" for reason in infeasible_reasons)
        infeasible_banner_html = (
            '<section class="infeasible-banner" role="alert">'
            '<h2>INFEASIBLE 結構／物理不可行警告</h2>'
            f"<ul>{reason_items}</ul>"
            "</section>"
        )

    kpi_rows_html = []
    for key, label, unit, rule in _KPI_ROWS:
        b_val = base_kpis.get(key)
        c_val = curr_kpis.get(key)
        decimals = 2 if unit in ("kg", "min", "m/s", "deg") else 4
        diff_str = _fmt_delta(b_val, c_val, decimals=decimals)
        try:
            changed = b_val is not None and c_val is not None and abs(float(c_val) - float(b_val)) > 1e-9
        except (TypeError, ValueError):
            changed = False
        delta_cls = "mono num delta-changed" if changed else "mono num muted"
        kpi_rows_html.append(
            "<tr>"
            f"<td>{_esc(label)}</td>"
            f'<td class="mono">{_esc(unit)}</td>'
            f'<td class="mono num">{_esc(_fmt_num(b_val, decimals))}</td>'
            f'<td class="mono num">{_esc(_fmt_num(c_val, decimals))}</td>'
            f'<td class="{delta_cls}">{_esc(diff_str)}</td>'
            f'<td class="mono muted">{_esc(rule)}</td>'
            "</tr>"
        )

    if delta is not None:
        resolved_html = _render_redline_list(
            list(delta.get("redlines_resolved") or []),
            "目前無已解除紅線。",
            "badge-ok",
            "RESOLVED",
        )
        remaining_html = _render_redline_list(
            list(delta.get("redlines_remaining") or []),
            "無殘餘硬紅線違規。",
            "badge-warn",
            "REMAINING",
        )
        introduced_html = _render_redline_list(
            list(delta.get("redlines_introduced") or []),
            "未新增任何紅線違規。",
            "badge-danger",
            "INTRODUCED",
        )
    else:
        resolved_html = '<p class="muted">尚未套用任何核准修改（與基準機一致）。</p>'
        remaining_html = _render_redline_list(
            list(base_redlines.get("open_fails") or []),
            "基準機無硬紅線違規。",
            "badge-danger",
            "BASELINE FAIL",
        )
        introduced_html = '<p class="muted">未新增任何紅線違規。</p>'

    if applied_patches:
        patch_rows = "".join(
            "<tr>"
            f'<td class="mono">{_esc(p.get("card_id", ""))}</td>'
            f'<td class="mono">{_esc(p.get("param", ""))}</td>'
            f'<td class="mono num">{_esc(p.get("new_value", ""))} {_esc(p.get("unit", ""))}</td>'
            f'<td>{_esc(p.get("rationale", ""))}</td>'
            "</tr>"
            for p in applied_patches
        )
        patches_section = (
            '<section class="panel">'
            "<h2>已套用非破壞性參數修補 (Applied Patches)</h2>"
            "<table><thead><tr>"
            "<th>Card ID</th><th>SI 參數路徑</th><th>套用數值</th><th>工程依據</th>"
            f"</tr></thead><tbody>{patch_rows}</tbody></table>"
            "</section>"
        )
    else:
        patches_section = (
            '<section class="panel">'
            "<h2>已套用非破壞性參數修補 (Applied Patches)</h2>"
            '<p class="muted">目前處於原始基準機狀態，未套用記憶體內修改。</p>'
            "</section>"
        )

    if decisions:
        decision_rows = []
        for rec in decisions:
            action = str(rec.get("action", ""))
            badge = (
                '<span class="badge badge-ok">APPROVE</span>'
                if action == "APPROVE"
                else '<span class="badge badge-warn">REJECT</span>'
            )
            patch = rec.get("applied_patch")
            if isinstance(patch, dict):
                patch_summary = f'{patch.get("param", "")} = {patch.get("new_value", "")} {patch.get("unit", "")}'
            else:
                patch_summary = "未套用（駁回）"
            decision_rows.append(
                "<tr>"
                f'<td class="mono">{_esc(rec.get("timestamp_utc", ""))}</td>'
                f'<td class="mono">{_esc(rec.get("card_id", ""))}</td>'
                f"<td>{badge}</td>"
                f'<td class="mono">{_esc(patch_summary)}</td>'
                f'<td>{_esc(rec.get("engineer_reason", ""))}</td>'
                "</tr>"
            )
        decisions_html = (
            "<table><thead><tr>"
            "<th>UTC 時間戳</th><th>Card ID</th><th>決策</th><th>套用修補</th><th>工程師決策理由 (Mandatory)</th>"
            f"</tr></thead><tbody>{''.join(decision_rows)}</tbody></table>"
        )
    else:
        decisions_html = '<p class="muted">本次稽核工作階段尚無 HITL 決策紀錄。</p>'

    html_doc = f"""<!DOCTYPE html>
<html lang="zh-Hant" data-theme="light">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>coding101-uav-audit 離線紅隊工程稽核報告</title>
  <style>
    :root,
    [data-theme="light"] {{
      --bg-canvas: #F4F6F9;
      --bg-surface: #FFFFFF;
      --bg-elevated: #EEF2F7;
      --text-primary: #0F172A;
      --text-secondary: #334155;
      --text-muted: #526071;
      --border-subtle: rgba(15, 23, 42, 0.12);
      --border-strong: rgba(15, 23, 42, 0.28);
      --accent-primary: #2563EB;
      --accent-contrast: #FFFFFF;
      --status-ok: #15803D;
      --status-warn: #B45309;
      --status-danger: #B91C1C;
      --status-info: #0369A1;
    }}

    [data-theme="dark"] {{
      --bg-canvas: #101319;
      --bg-surface: #151A23;
      --bg-elevated: #1E2533;
      --text-primary: #E8ECF4;
      --text-secondary: #A0AAB8;
      --text-muted: #8895A8;
      --border-subtle: rgba(148, 163, 184, 0.16);
      --border-strong: rgba(148, 163, 184, 0.34);
      --accent-primary: #2563EB;
      --accent-contrast: #FFFFFF;
      --status-ok: #22C55E;
      --status-warn: #F59E0B;
      --status-danger: #EF4444;
      --status-info: #38BDF8;
    }}

    @media print {{
      :root,
      [data-theme="dark"],
      [data-theme="light"] {{
        --bg-canvas: #FFFFFF;
        --bg-surface: #FFFFFF;
        --bg-elevated: #F8FAFC;
        --text-primary: #0F172A;
        --text-secondary: #334155;
        --text-muted: #526071;
        --border-subtle: #CBD5E1;
        --border-strong: #64748B;
        --accent-primary: #1D4ED8;
        --accent-contrast: #FFFFFF;
        --status-ok: #15803D;
        --status-warn: #B45309;
        --status-danger: #B91C1C;
        --status-info: #0369A1;
      }}
      body {{
        padding: 0;
        background: var(--bg-canvas);
      }}
      .panel {{
        break-inside: avoid;
      }}
    }}

    * {{
      box-sizing: border-box;
    }}

    body {{
      margin: 0;
      padding: 20px;
      background: var(--bg-canvas);
      color: var(--text-primary);
      font-family: "Segoe UI", -apple-system, BlinkMacSystemFont, "PingFang TC", "Noto Sans TC", "Microsoft JhengHei", sans-serif;
      font-size: 13px;
      font-weight: 400;
      line-height: 1.6;
    }}

    .container {{
      max-width: 1080px;
      margin: 0 auto;
    }}

    .disclaimer-banner {{
      background: var(--bg-elevated);
      border: 1px solid var(--border-strong);
      border-left: 4px solid var(--status-info);
      color: var(--text-primary);
      padding: 10px 14px;
      font-size: 12px;
      font-weight: 700;
      line-height: 1.4;
      margin-bottom: 16px;
    }}

    .report-header {{
      background: var(--bg-surface);
      border: 1px solid var(--border-subtle);
      padding: 16px 20px;
      margin-bottom: 16px;
    }}

    .report-header h1 {{
      margin: 0 0 8px 0;
      font-size: 16px;
      font-weight: 700;
      line-height: 1.25;
      color: var(--text-primary);
    }}

    .meta-row {{
      display: flex;
      flex-wrap: wrap;
      gap: 16px;
      font-size: 12px;
      color: var(--text-secondary);
    }}

    .infeasible-banner {{
      background: var(--bg-surface);
      border: 1px solid var(--status-danger);
      border-left: 4px solid var(--status-danger);
      padding: 12px 16px;
      margin-bottom: 16px;
    }}

    .infeasible-banner h2 {{
      margin: 0 0 6px 0;
      font-size: 14px;
      font-weight: 700;
      color: var(--status-danger);
    }}

    .infeasible-banner ul {{
      margin: 0;
      padding-left: 18px;
      color: var(--text-primary);
    }}

    .panel {{
      background: var(--bg-surface);
      border: 1px solid var(--border-subtle);
      padding: 16px 20px;
      margin-bottom: 16px;
    }}

    .panel h2 {{
      margin: 0 0 12px 0;
      font-size: 14px;
      font-weight: 700;
      line-height: 1.25;
      color: var(--text-primary);
      border-bottom: 1px solid var(--border-subtle);
      padding-bottom: 6px;
    }}

    .panel h3 {{
      margin: 0 0 8px 0;
      font-size: 12px;
      font-weight: 700;
      color: var(--text-secondary);
    }}

    table {{
      width: 100%;
      border-collapse: collapse;
      font-size: 13px;
    }}

    thead th {{
      text-align: left;
      font-weight: 700;
      font-size: 12px;
      color: var(--text-secondary);
      background: var(--bg-elevated);
      border-bottom: 1px solid var(--border-strong);
      padding: 8px 10px;
    }}

    tbody td {{
      border-bottom: 1px solid var(--border-subtle);
      padding: 7px 10px;
      vertical-align: top;
    }}

    .mono {{
      font-family: "JetBrains Mono", "Cascadia Code", Consolas, "SFMono-Regular", Menlo, monospace;
      font-variant-numeric: tabular-nums;
    }}

    .num {{
      text-align: right;
      white-space: nowrap;
    }}

    .delta-changed {{
      font-weight: 700;
      color: var(--accent-primary);
    }}

    .muted {{
      color: var(--text-muted);
    }}

    .delta-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
      gap: 14px;
    }}

    .delta-col {{
      border: 1px solid var(--border-subtle);
      background: var(--bg-elevated);
      padding: 12px;
    }}

    .redline-list {{
      list-style: none;
      margin: 0;
      padding: 0;
      display: flex;
      flex-direction: column;
      gap: 6px;
    }}

    .badge {{
      display: inline-block;
      padding: 1px 6px;
      font-size: 11px;
      font-weight: 700;
      line-height: 1.4;
      border: 1px solid currentColor;
      white-space: nowrap;
    }}

    .badge-ok {{
      color: var(--status-ok);
    }}

    .badge-warn {{
      color: var(--status-warn);
    }}

    .badge-danger {{
      color: var(--status-danger);
    }}

    .badge-info {{
      color: var(--status-info);
    }}

    footer {{
      border-top: 1px solid var(--border-strong);
      padding-top: 12px;
      font-size: 12px;
      color: var(--text-muted);
    }}
  </style>
</head>
<body>
  <div class="container">
    <div class="disclaimer-banner" role="note">{_esc(ANALYTICAL_MODEL_DISCLAIMER)}</div>

    <header class="report-header">
      <h1>coding101-uav-audit 固定翼無人機紅隊工程稽核報告</h1>
      <div class="meta-row">
        <span>基準機型：<strong class="mono">{config_name}</strong></span>
        <span>計算口徑：<strong class="mono">{caliber}</strong></span>
        <span>狀態：{overall_badge}</span>
        <span>修改狀態：<strong>{'已套用 ' + str(len(applied_patches)) + ' 項修補' if is_modified else '基準機未修改'}</strong></span>
        <span>產出時間：<span class="mono">{_esc(generated_utc)}</span></span>
      </div>
    </header>

    {infeasible_banner_html}

    <section class="panel">
      <h2>基準機與現行組態 KPI 對照表 (Baseline vs Current)</h2>
      <table>
        <thead>
          <tr>
            <th>工程指標</th>
            <th>單位</th>
            <th class="num">基準值 (Before)</th>
            <th class="num">現行值 (After)</th>
            <th class="num">變化量 (Delta)</th>
            <th>紅線門檻</th>
          </tr>
        </thead>
        <tbody>
          {''.join(kpi_rows_html)}
        </tbody>
      </table>
    </section>

    <section class="panel">
      <h2>紅線違規變化追蹤 (Redline Delta)</h2>
      <div class="delta-grid">
        <div class="delta-col">
          <h3>已解除紅線 (Resolved)</h3>
          {resolved_html}
        </div>
        <div class="delta-col">
          <h3>殘餘紅線 (Remaining)</h3>
          {remaining_html}
        </div>
        <div class="delta-col">
          <h3>新增違規 (Introduced)</h3>
          {introduced_html}
        </div>
      </div>
    </section>

    {patches_section}

    <section class="panel">
      <h2>HITL 工程決策稽核軌跡 (Decision Audit Trail)</h2>
      {decisions_html}
    </section>

    <footer>
      <p>
        <strong>引用與透明揭露：</strong>本系統（coding101-uav-audit v{_esc(__version__)}）採用 MIT 授權之確定性物理引擎
        <code class="mono">vortra-core (v1.1.1-General)</code> 執行 L1 飛行器物理求解與紅線校驗，並結合 Google Gemini
        （<code class="mono">gemini-3.5-flash-lite</code>）結構化輸出或離線重播模式輔助紅隊診斷；所有參數修改均經確定性 8 參數 SI
        白名單護欄驗證，並由人類工程師填寫強制決策理由核准後始生效。
      </p>
    </footer>
  </div>
</body>
</html>
"""
    return scrub_secrets(html_doc)

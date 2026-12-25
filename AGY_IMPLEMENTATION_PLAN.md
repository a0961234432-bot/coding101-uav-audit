# AGY_IMPLEMENTATION_PLAN — `coding101-uav-audit`

本計畫依據 Cloud HQ Advisory Handoff Pack 與實機 L1 盤點 `vortra-core@v1.1.1-General` 結果定案。

## 1. 實機盤點確認之 `vortra_core` 介面
- `from vortra_core.physics.solver import solve_single`
  - 簽名：`solve_single(spec: AircraftSpec, mode: FidelityLevel | None = None, caliber: Literal['limit', 'bom'] = 'limit', provider: FidelityProvider | None = None) -> SolveBundle`
- `from vortra_core.schema.aircraft import AircraftSpec`
  - 電池欄位：`spec.battery.capacity_ah`、`spec.battery.mass_kg`（`bom_items` 含 `formula_rule: batt` 時自動同步計入 `mass.m_batt_kg` 與 `mass.w_act_kg`）。
- `SolveBundle` 關鍵欄位：
  - `aerodynamics.v_stall_ms`、`aerodynamics.l_over_d`、`aerodynamics.cd0`
  - `mass.oew_kg`、`mass.mtow_des_kg`、`mass.w_act_kg`、`mass.m_batt_kg`
  - `stability.sm_c1`、`stability.sm_c3`
  - `propulsion.t_real_min`、`propulsion.roc_s0_ms`、`propulsion.i_sag_pk_a`
  - `structures.sf_spar`、`structures.sf_buck`、`structures.theta_boom_deg`、`structures.sf_skin_90`
  - `redlines.hard_passed`、`redlines.hard_checks`、`redlines.diagnostic_checks`、`redlines.open_warns`、`redlines.open_fails`
- 主審計口徑採用 `caliber="bom"`，同步保留 `spec.mission.mtow_limit_kg` 上限對照。

## 2. 模組佈局（`src/uav_audit/`）
- `src/uav_audit/isolation.py`：`VORTRA_DATA_DIR` 必須為空之強制護欄。
- `src/uav_audit/engine.py`：匿名基準機載入、`solve_single(..., mode="L1", caliber="bom")` 封裝與 KPI/紅線摘要提取。
- `src/uav_audit/schemas.py`（Slice 1）：Pydantic V2 (`extra="forbid"`) `ProposedPatch`、`AuditCard`、`RedTeamAuditReport`、`AuditDecisionRecord`。
- `src/uav_audit/patch_guard.py`（Slice 1）：8-param SI 白名單、上下界、電池比能量聯動、深拷貝重建 `AircraftSpec` + `PhysicsValidationError` Fail-Closed 檢核。
- `src/uav_audit/audit_agent.py`（Slice 1）：`google-genai>=3.0.0,<4.0.0` 呼叫 `gemini-3.5-flash-lite` Structured Output（禁傳 sampling/thinking 參數、`<=12s` 總預算、僅 200 驗證失敗重試 1 次）與 `<500ms` `offline_replay` 降級。
- `src/uav_audit/audit_log.py`（Slice 2）：`logs/audit_log.jsonl` append-only + `threading.Lock` + `flush()`。
- `src/uav_audit/report.py`（Slice 2）：離線 HTML 稽核報告（含頂部解析模型適用邊界聲明）。
- `src/uav_audit/app.py`：FastAPI `:8766`、`/api/health`、Header-only BYOK (`X-Gemini-Api-Key`) 與防洩漏 exception handler。
- `src/uav_audit/static/`：單頁 Cool Blue-Slate 離線 UI（零外部 CDN）。

## 3. 垂直切片與 Gate
- **Slice 0**：Layer 1 4 件組底座 + `pyproject.toml` + `VORTRA_DATA_DIR` 護欄 + `data/sample_uav_baseline.yaml`（穩定觸發 2–3 項紅線違規含 `sf_spar < 2.0`）+ `:8766` `/api/health`。
  - Gate：`uv sync --python 3.13 --locked --extra dev`、`ruff check` 0 錯、`node --check`、`pytest -q`（T-01 + 隔離 + `/api/health`）、`check_anonymity.py` exit 0、`../vortra-core` 零變更。
- **Slice 1**：`schemas.py` + `patch_guard.py` + `audit_agent.py` + `data/replay_cards.json`。
  - Gate：`pytest` 通過 T-02、T-03、T-04（`<500ms`）、T-05（BYOK 零洩漏）、T-07（電池比能量聯動）。
- **Slice 2**：HITL Approve/Reject（空白理由 422）、非破壞性快照 Delta/`INFEASIBLE`/Revert、`audit_log.jsonl`、HTML 報告、單頁 UI。
  - Gate：`pytest` 通過 T-06、`node --check`、`:8766` 瀏覽器零 console error。
- **Slice 3**：`scripts/export_blind_submission.py` 實測、pre-commit 觸發實測、CI 全綠、`../vortra-core` 零變更、tag `v0.1.0-prelim-freeze`。
  - Gate：T-08 + 全套測試綠燈。

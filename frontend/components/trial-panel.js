import {can, esc} from "/ui.js";
import {coordinate} from "../counter.js";
import {openTrial, recordTrialShot, switchTrial} from "../workbench.js";
import {action} from "./status.js";

const sideName = side => side === "candidate" ? "新档" : "旧档";

function shotCell(shot, inZoneSet) {
  if (!shot) return '<span class="empty-shot">待录</span>';
  const outside = inZoneSet && !inZoneSet.has(shot.code);
  return `<span class="shot-reading${outside ? " out-of-zone" : ""}" title="${outside ? "出界照记" : ""}">
    ${coordinate(shot.observed_x)} / ${coordinate(shot.observed_y)}${outside ? " · 出界" : ""}</span>`;
}

function inputRow(sessionCode, roundNo, side, shot) {
  return `<form data-shot-form data-round="${roundNo}" data-side="${side}">
    <div class="compact-controls">
      <input name="observed_x" type="number" min="-20" max="170" step=".1"
        value="${shot ? coordinate(shot.observed_x) : ""}" placeholder="距网" required
        aria-label="第${roundNo}轮${sideName(side)}距网">
      <input name="observed_y" type="number" min="-100" max="100" step=".1"
        value="${shot ? coordinate(shot.observed_y) : ""}" placeholder="横向" required
        aria-label="第${roundNo}轮${sideName(side)}横向">
    </div>
    <button type="submit">${shot ? "覆盖重录" : "记球"}</button>
  </form>`;
}

export function trialPanel(preset, review, reload) {
  if (!preset) return "";
  if (!review) {
    if (preset.state !== "draft" || !can("operator", "admin")) return "";
    return `<section class="court-side trial-panel"><h2>换球试打 · 六轮对比</h2>
      <p class="validation-note">用模型荐档与同组同区的生效预设各打六轮，每轮两档各一球；出界照记，重录覆盖不重复记球。</p>
      <form id="trial-start"><button type="submit">对生效旧档开试打会</button>
      <p role="status" data-status hidden></p></form></section>`;
  }
  const {session, rounds, comparisons, candidate_wins, required_wins, eligible, retest_reason, notice} = review;
  const ended = session.status !== "open";
  const mayRecord = !ended && can("operator", "admin");
  const candidateOutside = new Set(
    (comparisons || []).filter(row => row.candidate_in_zone === false)
      .map(row => rounds.find(item => item.round_no === row.round_no)?.candidate?.code)
      .filter(Boolean),
  );
  const baselineOutside = new Set(
    (comparisons || []).filter(row => row.baseline_in_zone === false)
      .map(row => rounds.find(item => item.round_no === row.round_no)?.baseline?.code)
      .filter(Boolean),
  );
  const compareMap = new Map((comparisons || []).map(row => [row.round_no, row]));
  const progressText = candidate_wins === null
    ? `已录 ${review.progress?.shots ?? 0} / 12 球`
    : `新档更近 ${candidate_wins} / 6 轮（需 ≥ ${required_wins}）`;
  return `<section class="court-side trial-panel" data-session="${esc(session.code)}">
    <h2>换球试打 · 六轮对比</h2>
    <p class="validation-note">试打会 ${esc(session.code)} · ${esc(session.status === "open" ? "进行中" : session.status === "switched" ? "已换档" : "已作废")}
      <br>新档 ${esc(session.candidate_code)} 对旧档 ${esc(session.baseline_code)}<br>${esc(progressText)}</p>
    <div class="table-frame"><table class="trial-table">
      <thead><tr><th>轮次</th><th>新档落点</th><th>旧档落点</th><th>对比</th></tr></thead>
      <tbody>${rounds.map(row => {
        const mark = compareMap.get(row.round_no);
        const verdict = !mark ? "—" :
          mark.candidate_closer ? `<strong class="win">新档近 ${coordinate(mark.candidate_distance)} vs ${coordinate(mark.baseline_distance)}</strong>`
          : `旧档近 ${coordinate(mark.baseline_distance)} vs ${coordinate(mark.candidate_distance)}`;
        return `<tr><td>第 ${row.round_no} 轮</td>
          <td>${shotCell(row.candidate, candidateOutside)}${mayRecord ? inputRow(session.code, row.round_no, "candidate", row.candidate) : ""}</td>
          <td>${shotCell(row.baseline, baselineOutside)}${mayRecord ? inputRow(session.code, row.round_no, "baseline", row.baseline) : ""}</td>
          <td>${verdict}</td></tr>`;
      }).join("")}</tbody>
    </table></div>
    ${notice ? `<p class="validation-note">${esc(notice)}</p>` : ""}
    ${ended ? `<p class="validation-note">${session.status === "switched" ? "新档已生效、旧档已退役，教练按新档接训。" : "本场试打已作废，旧档仍为训练生效档。"}</p>` : ""}
    ${!ended && candidate_wins !== null ? `<p class="validation-note ${eligible ? "eligible" : "ineligible"}">
      ${eligible ? `已满足换档条件：新档 ${candidate_wins} 轮更近，且六球通过原复测。` : `暂不满足换档条件：${retest_reason || `新档仅 ${candidate_wins} 轮更近，需至少 ${required_wins} 轮。`}`}</p>` : ""}
    ${!ended && eligible && can("admin") ? '<button class="quiet" type="button" data-switch>原子换档（新档生效 · 旧档退役）</button>' : ""}
    <p role="status" data-status hidden></p></section>`;
}

export function bindTrialPanel(root, preset, reload) {
  const start = root.querySelector("#trial-start");
  if (start) start.onsubmit = event => {
    event.preventDefault();
    action(event.submitter, start, async () => {
      await openTrial(preset.code);
      await reload();
    });
  };
  root.querySelectorAll("[data-shot-form]").forEach(form => {
    form.onsubmit = event => {
      event.preventDefault();
      const panel = form.closest(".trial-panel");
      const sessionCode = panel.dataset.session;
      action(event.submitter, panel, async () => {
        const inputs = Object.fromEntries(new FormData(form));
        await recordTrialShot(sessionCode, {
          round_no: Number(form.dataset.round), side: form.dataset.side,
          observed_x: Number(inputs.observed_x), observed_y: Number(inputs.observed_y),
        });
        await reload();
      });
    };
  });
  const switchButton = root.querySelector("[data-switch]");
  if (switchButton) switchButton.onclick = () =>
    action(switchButton, switchButton.closest(".trial-panel"), async () => {
      const sessionCode = switchButton.closest(".trial-panel").dataset.session;
      await switchTrial(sessionCode);
      await reload();
    });
}

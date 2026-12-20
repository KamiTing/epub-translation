"""讀者計時的本機彙整。未核實的分母保持空白，不會從開窗時間推估已讀量。"""
import argparse
from collections import Counter
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "local-validation" / "P5e-3" / "clock"
PHASES = ("prep", "read", "active", "wait", "rest", "after", "manual", "task")
MARKS = ("necessary", "preference", "cancel", "false_alarm", "forced", "blocked")


def summarize(record, read_chars=None, source_chars=None):
    if record.get("schema") != 1 or not isinstance(record.get("events"), list):
        raise ValueError("不支援的計時格式")
    for denominator in (read_chars, source_chars):
        if denominator is not None and (type(denominator) is not int or denominator <= 0):
            raise ValueError("分母須為正整數，無法核實請省略")
    elapsed, marks, reading_marks = Counter(), Counter(), Counter()
    uncertain = False
    current = longest = 0
    context = None
    for ev in record["events"]:
        phase, action, ms = ev["phase"], ev["action"], ev["ms"]
        if phase not in (*PHASES, "idle") or type(ms) is not int or ms < 0 or (phase == "idle" and ms):
            raise ValueError("無效時段")
        if action not in (*MARKS, "switch", "stop", "close", "live", "interrupted"):
            raise ValueError("無效記次")
        elapsed[phase] += ms
        uncertain |= action in ("live", "interrupted")
        # A pause, a lookup wait or an event mark does not create a new correction.
        if phase not in ("rest", "wait"):
            context = phase
        if phase == "active":
            current += ms
            longest = max(longest, current)
        elif phase not in ("rest", "wait"):
            current = 0
        if action in MARKS:
            marks[phase, action] += 1
            if context in ("read", "active"):
                reading_marks[action] += 1
    has_read = elapsed["read"] > 0
    known = has_read and read_chars is not None and not uncertain
    return {
        "session": record["session"], "version": record["version"],
        "seconds": {p: elapsed[p] / 1000 for p in PHASES},
        "marks_by_phase": {p: {k: marks[p, k] for k in MARKS} for p in PHASES if elapsed[p] or any(marks[p, k] for k in MARKS)},
        "reading_events": {k: reading_marks[k] for k in MARKS} if has_read else None,
        "longest_active_seconds": longest / 1000 if has_read else None,
        "needs_time_confirmation": uncertain,
        "read_chars": read_chars, "source_chars": source_chars,
        "per_10k_read": {
            "corrections": round(10000 * reading_marks["necessary"] / read_chars, 3),
            "active_seconds": round(10 * elapsed["active"] / read_chars, 3),
        } if known else None,
        "observations_only": not known or read_chars < 10000,
        "manual_minutes_per_10k_source": round(elapsed["manual"] / 6 / source_chars, 3)
            if source_chars and elapsed["manual"] and not uncertain else None,
        "notes": [
            "計次僅依讀者登記。漏計、無法歸類的等待和分母請人工核對，沒有登記不可直接推論沒有錯漏。",
            "自然閱讀統計排除讀前、讀後、人工精譯與指定操作的記次。連續查改合併計時，純等待和休息另列。",
            "少於一萬實讀字只作觀察。沒有獨立抽查、覆寫及跨章證據，不作整體達標判定。",
        ],
    }


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("session", type=int)
    ap.add_argument("--read-chars", type=int, help="確認已讀的繁中正文去重字數")
    ap.add_argument("--source-chars", type=int, help="人工親閱過的日文正文去重字數")
    args = ap.parse_args()
    path = ROOT / f"{args.session}.json"
    if path.with_suffix(".json.lock").exists():
        ap.error("請先停表並關閉計時器")
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if data.get("session") != args.session:
        ap.error("計時場次不符")
    print(json.dumps(summarize(data, args.read_chars, args.source_chars), ensure_ascii=False, indent=2))

"""Offline disposition experiment. No store, model, or network access."""
from dataclasses import dataclass, field
import hashlib
import json
import re


def digest(value):
    encoded = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode()).hexdigest()


@dataclass(frozen=True)
class Group:
    key: str
    priority: str
    line: int  # one-based non-empty paragraph
    quote: str
    action: str  # reuse the existing correction, hold, or keep current


def integrate(source, selected, proposal, basis, groups, votes, *, protected=False):
    """Compare a pinned set of paragraphs. Never publish or mutate the input.

    Only use this for previously aligned, independent, single-paragraph changes.
    The caller supplies editorial decisions, not a translation or a fresh vote.
    """
    result = dict(candidate=proposal, selected=selected, working=selected,
                  attempts=[], blockers=[], protected=protected, groups=[],
                  missing=["audit", "recheck"], eligible=False)

    def stop(reason):
        result["blockers"].append(reason)
        result["attempts"].clear()
        return result

    if basis != digest([source, selected, proposal]):
        return stop("basis_changed")
    marker = re.compile(r"\[\[[a-f0-9]{8}:\d+\]\]")
    pieces = [text.splitlines(keepends=True) for text in (source, selected, proposal)]
    indices = [[i for i, s in enumerate(lines) if s.strip() and not marker.fullmatch(s.strip())]
               for lines in pieces]
    if not indices[0] or not (len(indices[0]) == len(indices[1]) == len(indices[2])):
        return stop("alignment")
    for text in (selected, proposal):
        if marker.findall(text) != marker.findall(source):
            return stop("format")
    # Different blank line counts are immaterial. Inline markup and ambiguous
    # boundaries require a richer alignment record than this experiment has.
    boundaries = []
    for lines, positions in zip(pieces, indices):
        if any("[[" in lines[i] or "]]" in lines[i] for i in positions):
            return stop("inline_markup")
        boundaries.append([s.strip() if i not in positions else "*"
                           for i, s in enumerate(lines) if s.strip()])
    if not boundaries[0] == boundaries[1] == boundaries[2]:
        return stop("boundary_changed")
    if not groups:
        return stop("missing_disposition")
    output = pieces[1].copy()
    seen, occupied = set(), set()
    for g in groups:
        if g.key in seen or g.line in occupied:
            return stop("duplicate_or_overlap")
        if g.priority not in ("S", "A", "B", "C") or g.action not in ("reuse", "hold", "keep"):
            return stop("unknown_disposition")
        if not (1 <= g.line <= len(indices[0])):
            return stop("position")
        a, b, c = (idx[g.line - 1] for idx in indices)
        if not g.quote or pieces[0][a].strip() != g.quote:
            return stop("source_mismatch")
        occupied.add(g.line)
        seen.add(g.key)
        result["groups"].append(vars(g).copy())
        if g.action == "hold":
            result["blockers"].append(g.key)
        elif g.action == "reuse" and g.priority in ("S", "A"):
            before = digest("".join(output))
            ending = output[b][len(output[b].rstrip("\r\n")):]
            output[b] = pieces[2][c].rstrip("\r\n") + ending
            result["attempts"].append(dict(key=g.key, before=before, after=digest("".join(output))))
    result["working"] = "".join(output)
    target = digest(result["working"])
    result["missing"] = [stage for stage in ("audit", "recheck")
                         if votes.get(stage, {}).get("target_hash") != target
                         or votes[stage].get("verdict") != "approved"]
    result["eligible"] = not (protected or result["blockers"] or result["missing"])
    return result


@dataclass
class Desk:
    source: str
    main: str
    extras: dict
    validate: object
    confirmed: str | None = None
    questions: list = field(default_factory=list)

    def view(self, *expand):
        return dict(source=self.source, main=self.main, **{k: self.extras[k] for k in expand})

    def edit(self, text):
        self.validate(text)
        self.main, self.confirmed = text, None

    def ask(self, question):
        if question.strip():
            self.questions.append((digest([self.source, self.main]), question))

    def confirm(self):
        self.validate(self.main)
        self.confirmed = digest([self.source, self.main])

    @property
    def complete(self):
        return self.confirmed == digest([self.source, self.main])


@dataclass(frozen=True)
class Rule:
    identity: str
    form: str
    target: str
    first: int
    last: int
    evidence: str
    approved: bool


def deliver(rules, identity, form, chapter):
    """Synthetic exact-scope control. Ambiguity cannot create an approval."""
    found = [r for r in rules if r.identity == identity and r.form == form
             and r.first <= chapter <= r.last and r.approved and r.evidence and r.target]
    return found[0] if len(found) == 1 else None


def effect(expected, delivered, used, *, created, approved):
    """'used' is a verified application of a rule, never a spelling match."""
    if used and not approved:
        return "unauthorized_spread"
    if not created:
        return "not_created"
    if not approved:
        return "unapproved"
    if not delivered:
        return "not_retrieved"
    if used is None:
        return "effect_unmeasured"
    return "correct" if used == expected == delivered.target else "misused"
